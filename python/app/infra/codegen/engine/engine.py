"""代码生成引擎，对应 Java CodegenEngine（Velocity 模板），规则同 Go 参照 `internal/infra/codegen/engine.go`。

模板用 Jinja2 改写（`codegen/templates/`）：语句用 `<% %>`、表达式用 `<%= %>`、注释用 `<%# #%>`，
避免与 Vue 的 `{{ }}` 冲突。只含语句或注释的行去掉行首空白与换行（模拟 Velocity 2 的 space gobbling，
lines 模式），其余文字原样保留；未定义的
变量报错（StrictUndefined），不转义。首版只支持 Vue3 Element Plus（frontType 20）与单表（ONE）、子表单独生成（SUB）
两种模板类型；Java 配置固定为 deleteBatchEnable=true、importEnable=false、unitTestEnable=false、voType=VO
（yudao-server 的 application.yaml），模板按这组取值展开。后端生成 Python 代码代替 Java 代码（`engine_python.py`）；
`sql/sql.sql` 与三个 Vue 文件与 Java 逐字节一致（测试对照 Java 实跑的摘要）。
"""

from __future__ import annotations

import functools
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jinja2 import Environment, FunctionLoader, StrictUndefined, Template

from app.infra.codegen.engine.engine_python import PyContext, line_comment, new_py_context, py_comment, py_str
from app.infra.codegen.meta import (
    count_of,
    equals_ignore_case,
    lower_first,
    remove_line_contains,
    remove_prefix,
    to_symbol_case,
    to_underline_case,
    upper_first,
)
from app.infra.enums import FRONT_TYPE_VUE3_ELEMENT_PLUS, SCENE_APP, TEMPLATE_ONE, TEMPLATE_SUB

TEMPLATE_DIR = Path(__file__).parent.parent / "templates"


class UnsupportedTemplateError(Exception):
    """首版不支持的前端类型或模板类型，按「功能未实现」返回。"""


class TemplateError(RuntimeError):
    """生成失败（Java Velocity 抛异常，系统异常）。"""


@dataclass(frozen=True, slots=True)
class GenFile:
    """生成的一个文件；按 Java 的生成顺序排列。"""

    path: str
    code: str


# ---------- 模板的读取与指令行 ----------

_TAG = re.compile(r"<%#.*?#%>|<%(?!=).*?%>", re.S)


def _directive_only(line: str) -> str | None:
    """一行除首尾空格、制表符外只有语句或注释标签时返回这些标签，否则为 None。"""
    body = line.removesuffix("\n").removesuffix("\r").strip(" \t")
    if not body:
        return None
    tags: list[str] = []
    while body:
        match = _TAG.match(body)
        if match is None:
            return None
        tags.append(match.group(0))
        body = body[match.end() :].lstrip(" \t")
    return "".join(tags)


def gobble_directive_lines(source: str) -> str:
    """只含语句或注释的行去掉行首空白与换行，只留下标签本身；输出表达式与文字所在的行原样保留。"""
    out: list[str] = []
    for line in source.splitlines(keepends=True):
        tags = _directive_only(line)
        out.append(line if tags is None else tags)
    return "".join(out)


def _load(name: str) -> str:
    return gobble_directive_lines((TEMPLATE_DIR / name).read_text(encoding="utf-8"))


@functools.cache
def _environment() -> Environment:
    env = Environment(
        loader=FunctionLoader(_load),
        block_start_string="<%",
        block_end_string="%>",
        variable_start_string="<%=",
        variable_end_string="%>",
        comment_start_string="<%#",
        comment_end_string="#%>",
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        autoescape=False,
    )
    env.globals.update(py_str=py_str, py_comment=py_comment, line_comment=line_comment)
    return env


def template(name: str) -> Template:
    return _environment().get_template(name)


# ---------- 模板上下文（CodegenEngine#initBindingMap 用到的变量） ----------


@dataclass(slots=True)
class GenColumn:
    """字段与模板里由 CodegenHelper 计算的派生值。"""

    column_name: str
    column_comment: str
    java_type: str
    java_field: str
    dict_type: str
    html_type: str
    list_operation_condition: str
    primary_key: bool
    nullable: bool
    create_operation: bool
    update_operation: bool
    list_operation: bool
    list_operation_result: bool
    is_collection: bool = False
    is_long_collection: bool = False
    is_collection_form_column: bool = False
    collection_ts_type: str = ""
    dict_method: str = ""
    dict_type_upper: str = ""
    java_type_lower: str = ""
    optional_in_ts: bool = False

    @classmethod
    def of(cls, row: Mapping[str, Any]) -> GenColumn:
        c = cls(
            column_name=row["column_name"],
            column_comment=row["column_comment"],
            java_type=row["java_type"],
            java_field=row["java_field"],
            dict_type=row["dict_type"] or "",
            html_type=row["html_type"],
            list_operation_condition=row["list_operation_condition"],
            primary_key=bool(row["primary_key"]),
            nullable=bool(row["nullable"]),
            create_operation=bool(row["create_operation"]),
            update_operation=bool(row["update_operation"]),
            list_operation=bool(row["list_operation"]),
            list_operation_result=bool(row["list_operation_result"]),
        )
        # CodegenHelper#isCollection、isLongCollection、getCollectionTsType
        c.is_collection = c.html_type == "checkbox" and c.java_type in ("String", "Integer", "Long")
        c.is_long_collection = c.is_collection and c.java_type == "Long"
        c.is_collection_form_column = c.is_collection and (c.create_operation or c.update_operation)
        if c.java_type == "String":
            c.collection_ts_type = "string[]"
        elif c.is_long_collection:
            c.collection_ts_type = "(number | string)[]"
        else:
            c.collection_ts_type = "number[]"
        # 模板里计算 $dictMethod 的分支
        if c.is_long_collection:
            c.dict_method = "getStrDictOptions"
        elif c.java_type in ("Integer", "Long", "Byte", "Short"):
            c.dict_method = "getIntDictOptions"
        elif c.java_type == "String":
            c.dict_method = "getStrDictOptions"
        elif c.java_type == "Boolean":
            c.dict_method = "getBoolDictOptions"
        else:
            c.dict_method = "getDictOptions"
        c.dict_type_upper = c.dict_type.upper()
        c.java_type_lower = c.java_type.lower()
        c.optional_in_ts = c.update_operation and not c.primary_key and not c.nullable
        return c

    @property
    def uses_attr_name(self) -> bool:
        """Vue 模板对列表查询、列表展示与表单字段计算 `$javaField.substring(0,1)`：字段名为空串时 Java 抛
        StringIndexOutOfBoundsException，整次生成失败。"""
        return self.list_operation or self.list_operation_result or self.create_operation or self.update_operation


@dataclass(frozen=True, slots=True)
class GenFunction:
    name: str
    op: str
    count: int


class _Table(dict[str, Any]):
    """模板里按属性读取表定义（`table.class_comment`）。"""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


@dataclass(slots=True)
class GenContext:
    table: _Table
    columns: list[GenColumn]
    primary_column: GenColumn | None
    simple_class_name: str
    simple_class_name_underline_case: str
    class_name_var: str
    simple_class_name_strike_case: str
    permission_prefix: str
    base_url: str
    db_type: str
    # sql 里的 ${table.parentMenuId}：为 null 时 Velocity 原样输出引用文本
    parent_menu_id: str
    functions: list[GenFunction]
    # Vue3 列表的行主键（row-key、编辑、删除与多选取的属性）：Java 模板写死 id，主键属性不是 id 的表改用主键的属性名
    primary_java_field: str = "id"
    py: PyContext | None = field(default=None)

    def variables(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


def new_context(db_type: str, table: Mapping[str, Any], columns: Sequence[Mapping[str, Any]]) -> GenContext:
    """CodegenEngine#initBindingMap（单表、子表单独生成）。"""
    gen_columns: list[GenColumn] = []
    primary: GenColumn | None = None
    for row in columns:
        column = GenColumn.of(row)
        if column.java_field == "" and column.uses_attr_name:
            raise TemplateError(f"字段 {column.column_name} 的 Java 属性名为空，无法生成代码")
        gen_columns.append(column)
        if primary is None and column.primary_key:
            primary = column
    class_name, module_name = table["class_name"], table["module_name"]
    # 去掉指定前缀，将 TestDictType 转换成 DictType（类名与模块名相同时保留）
    simple = class_name
    if not equals_ignore_case(class_name, module_name):
        simple = remove_prefix(class_name, upper_first(module_name))
    strike = to_symbol_case(simple, "-")
    parent_menu_id = table.get("parent_menu_id")
    ops = ("query", "create", "update", "delete", "export")
    # sql.vm：importEnable=false 时没有「导入」按钮
    functions = [GenFunction(name, ops[i], i + 1) for i, name in enumerate(("查询", "创建", "更新", "删除", "导出"))]
    ctx = GenContext(
        table=_Table(table),
        columns=gen_columns,
        primary_column=primary,
        simple_class_name=simple,
        simple_class_name_underline_case=to_underline_case(simple),
        class_name_var=lower_first(simple),
        simple_class_name_strike_case=strike,
        permission_prefix=f"{module_name}:{strike}",
        base_url=f"/{module_name}/{strike}",
        db_type=db_type,
        parent_menu_id="${table.parentMenuId}" if parent_menu_id is None else str(parent_menu_id),
        functions=functions,
        primary_java_field=primary.java_field if primary is not None and primary.java_field else "id",
    )
    ctx.py = new_py_context(ctx)
    return ctx


# ---------- 文件清单与生成 ----------


@dataclass(frozen=True, slots=True)
class _GenTemplate:
    name: str
    # Java 对应的模板路径：prettyCode 按它判断（Python 文件为空，改为语法检查）
    vm_path: str = ""

    def path(self, ctx: GenContext) -> str:
        table = ctx.table
        module, business = table["module_name"], table["business_name"]
        if self.name.startswith("python/"):
            # Python 包路径按合法化后的模块名、业务名（关键字加下划线后缀，空业务名取类名），与生成代码的导入一致
            if ctx.py is None:
                raise RuntimeError("生成上下文缺少 Python 包信息")
            name = self.name.removeprefix("python/").removesuffix(".j2")
            return f"python/app/{ctx.py.module_dir}/{ctx.py.business_dir}/{name}"
        if self.name == "sql/sql.sql.j2":
            return "sql/sql.sql"
        # CodegenEngine#vue3FilePath：`yudao-ui-${sceneEnum.basePackage}-vue3/src/`（admin 或 app）
        root = "yudao-ui-app-vue3/src/" if table["scene"] == SCENE_APP else "yudao-ui-admin-vue3/src/"
        return (
            root
            + {
                "vue3/index.vue.j2": f"views/{module}/{business}/index.vue",
                "vue3/form.vue.j2": f"views/{module}/{business}/{ctx.simple_class_name}Form.vue",
                "vue3/api.ts.j2": f"api/{module}/{business}/index.ts",
            }[self.name]
        )


SERVER_TEMPLATES = (
    *(
        _GenTemplate(f"python/{name}.py.j2")
        for name in ("__init__", "models", "error_code", "schemas", "repository", "service", "router")
    ),
    _GenTemplate("sql/sql.sql.j2", "codegen/sql/sql.vm"),
)
VUE3_TEMPLATES = (
    _GenTemplate("vue3/index.vue.j2", "codegen/vue3/views/index.vue.vm"),
    _GenTemplate("vue3/form.vue.j2", "codegen/vue3/views/form.vue.vm"),
    _GenTemplate("vue3/api.ts.j2", "codegen/vue3/api/api.ts.vm"),
)


def supports_template(table: Mapping[str, Any]) -> bool:
    """首版支持的组合：Vue3 Element Plus，单表或子表单独生成。"""
    return table["front_type"] == FRONT_TYPE_VUE3_ELEMENT_PLUS and table["template_type"] in (
        TEMPLATE_ONE,
        TEMPLATE_SUB,
    )


def execute(db_type: str, table: Mapping[str, Any], columns: Sequence[Mapping[str, Any]]) -> list[GenFile]:
    """CodegenEngine#execute：先后端（Python 代替 Java）与 sql/sql.sql，再前端。路径重复时报错
    （registerGeneratedSource）；生成的 Python 不是合法代码时报错。"""
    if not supports_template(table):
        raise UnsupportedTemplateError("代码生成首版只支持 Vue3 Element Plus 的单表与子表模板")
    ctx = new_context(db_type, table, columns)
    variables = ctx.variables()
    files: list[GenFile] = []
    seen: dict[str, str] = {}
    for item in (*SERVER_TEMPLATES, *VUE3_TEMPLATES):
        path = item.path(ctx)
        if path in seen:
            raise TemplateError(f"生成文件路径重复：{path}，来源模板：{seen[path]}、{item.name}")
        seen[path] = item.name
        code = template(item.name).render(variables)
        if item.vm_path:
            code = pretty_code(code, item.vm_path)
        else:
            try:
                compile(code, path, "exec", dont_inherit=True)
            except (SyntaxError, ValueError) as exc:
                raise TemplateError(f"生成的 {path} 不是合法的 Python 代码: {exc}") from exc
        files.append(GenFile(path, code))
    return files


_TRAILING_COMMA_BRACE = re.compile(r",\r?\n}")
_TRAILING_COMMA_INDENT_BRACE = re.compile(r",\r?\n  }")
_BLANK_LINE_SPACES = re.compile(r"^[\t ]+$", re.M)


def pretty_code(content: str, vm_path: str) -> str:
    """CodegenEngine#prettyCode：去掉 Vue 里多余的逗号与未使用的导入。"""
    if "vben5" not in vm_path and "vue3_admin_uniapp" not in vm_path:
        content = _TRAILING_COMMA_BRACE.sub("\n}", content)
        content = _TRAILING_COMMA_INDENT_BRACE.sub("\n  }", content)
    if count_of(content, "dateFormatter") == 1:
        content = remove_line_contains(content, "dateFormatter")
    if count_of(content, "this.refs") >= 1:
        content = content.replace("this.refs", "this.$refs")
    for name in ("getIntDictOptions", "getStrDictOptions", "getBoolDictOptions"):
        if count_of(content, name) == 1:
            content = content.replace(name + ", ", "")
    if count_of(content, "DICT_TYPE.") == 0:
        content = remove_line_contains(content, "DICT_TYPE")
    if "vue3_admin_uniapp" in vm_path:
        content = _BLANK_LINE_SPACES.sub("", content)
        if not content.endswith("\n"):
            content += "\n"
    return content
