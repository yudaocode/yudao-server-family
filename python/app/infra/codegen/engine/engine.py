"""代码生成引擎，对应 Java CodegenEngine（Velocity 模板），规则同 Go 参照 `internal/infra/codegen/engine.go`。

模板用 Jinja2 改写（`codegen/templates/`）：语句用 `<% %>`、表达式用 `<%= %>`、注释用 `<%# #%>`，
避免与 Vue 的 `{{ }}` 冲突。只含语句或注释的行去掉行首空白与换行（模拟 Velocity 2 的 space gobbling，
lines 模式），其余文字原样保留；未定义的
变量报错（StrictUndefined），不转义。支持 Vue3 Element Plus（20）与 Vben2（30）。
Java 配置固定为 deleteBatchEnable=true、importEnable=false、unitTestEnable=false、voType=VO
（yudao-server 的 application.yaml），模板按这组取值展开。后端生成 Python 代码代替 Java 代码（`engine_python.py`）；
`sql/sql.sql` 与前端文件与 Java 逐字节一致（测试对照 Java 实跑的摘要）。
"""

from __future__ import annotations

import functools
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jinja2 import Environment, FunctionLoader, StrictUndefined, Template

from app.infra.codegen.engine.engine_python import (
    PyContext,
    line_comment,
    link_subs,
    new_py_context,
    py_comment,
    py_str,
)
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
from app.infra.enums import (
    FRONT_TYPE_VUE3_ELEMENT_PLUS,
    FRONT_TYPE_VUE3_VBEN2_ANTD_SCHEMA,
    SCENE_APP,
    TEMPLATE_MASTER_ERP,
    TEMPLATE_MASTER_INNER,
    TEMPLATE_MASTER_NORMAL,
    TEMPLATE_ONE,
    TEMPLATE_SUB,
    TEMPLATE_TREE,
)

TEMPLATE_DIR = Path(__file__).parent.parent / "templates"
# 主子表的主表模板
MASTER_TEMPLATES = (TEMPLATE_MASTER_NORMAL, TEMPLATE_MASTER_ERP, TEMPLATE_MASTER_INNER)


class UnsupportedTemplateError(Exception):
    """不支持的前端类型或模板类型，按「功能未实现」返回。"""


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
    # 字段编号：主子表按它找子表的关联字段（subJoinColumnId）
    id: int = 0

    @classmethod
    def of(cls, row: Mapping[str, Any]) -> GenColumn:
        c = cls(
            id=int(row.get("id") or 0),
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

    def uses_sub_attr_name(self, master_template_type: int) -> bool:
        """子表字段：表单组件（form_sub_*）对新增、修改字段计算 `$javaField.substring(0,1)`，MASTER_ERP、MASTER_INNER 的
        列表组件（list_sub_*）对列表展示字段计算；MASTER_NORMAL 没有子表的列表组件。"""
        return (
            self.create_operation
            or self.update_operation
            or (self.list_operation_result and master_template_type != TEMPLATE_MASTER_NORMAL)
        )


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
    # 主子表（initBindingMap 的 subTables、subColumnsList、subJoinColumns 等）：主表上 subs 是各子表的上下文（按子表编号
    # 升序），子表上下文的 master 指向主表；join_* 为子表与主表关联的字段，many 为一对多（subJoinMany，null 按
    # false），field_name 为子表在主表 SaveReqVO、TS 接口里的属性名（一对多时加 s）
    subs: list[GenContext] = field(default_factory=list)
    master: GenContext | None = None
    join_column: GenColumn | None = None
    join_strike_case: str = ""
    join_name: str = ""
    many: bool = False
    field_name: str = ""
    # 树表按列编号选择父节点和名称，不依赖固定的列名。
    is_tree: bool = False
    tree_parent_column: GenColumn | None = None
    tree_name_column: GenColumn | None = None
    # 主表模板：MASTER_ERP 子表单独分页与增删改；MASTER_NORMAL、MASTER_INNER 主表的新增、修改带上子表（merges_subs）
    is_master: bool = False
    is_erp: bool = False
    is_normal: bool = False
    is_inner: bool = False
    merges_subs: bool = False

    def variables(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


def new_context(
    db_type: str,
    table: Mapping[str, Any],
    columns: Sequence[Mapping[str, Any]],
    sub_tables: Sequence[Mapping[str, Any]] = (),
    sub_columns_list: Sequence[Sequence[Mapping[str, Any]]] = (),
    master: GenContext | None = None,
) -> GenContext:
    """CodegenEngine#initBindingMap（单表、子表单独生成与主子表；同 PHP GenContext）。主表模板时 sub_tables 与
    sub_columns_list 是各子表及其字段，子表以 master 为主表递归建上下文：simpleClassName 只去掉模块名前缀，接口挂在
    主表路径下、用主表的权限，按 subJoinColumnId 找关联字段（找不到或其 Java 属性名为空时 Java 报错）；子表字段的
    Java 属性名为空时按子表组件实际用到的字段报错（见 GenColumn.uses_sub_attr_name）。"""
    template_type = table["template_type"]
    gen_columns: list[GenColumn] = []
    primary: GenColumn | None = None
    for row in columns:
        column = GenColumn.of(row)
        if master is None:
            uses = column.uses_attr_name
        else:
            uses = column.uses_sub_attr_name(master.table["template_type"])
        if column.java_field == "" and uses:
            raise TemplateError(f"字段 {column.column_name} 的 Java 属性名为空，无法生成代码")
        gen_columns.append(column)
        if primary is None and column.primary_key:
            primary = column
    class_name, module_name = table["class_name"], table["module_name"]
    # 去掉指定前缀，将 TestDictType 转换成 DictType（类名与模块名相同时保留；子表只去掉模块名前缀）
    simple = class_name
    if master is not None or not equals_ignore_case(class_name, module_name):
        simple = remove_prefix(class_name, upper_first(module_name))
    join: GenColumn | None = None
    if master is not None:
        join = next((c for c in gen_columns if c.id == table.get("sub_join_column_id")), None)
        if join is None:
            raise TemplateError(f"子表 {table['table_name']} 的关联字段不存在，无法生成代码")
        if join.java_field == "":
            raise TemplateError(f"子表 {table['table_name']} 的关联字段的 Java 属性名为空，无法生成代码")
    many = master is not None and bool(table.get("sub_join_many"))
    strike = to_symbol_case(simple, "-")
    parent_menu_id = table.get("parent_menu_id")
    ops = ("query", "create", "update", "delete", "export")
    # sql.vm：importEnable=false 时没有「导入」按钮
    functions = [GenFunction(name, ops[i], i + 1) for i, name in enumerate(("查询", "创建", "更新", "删除", "导出"))]
    is_master = master is None and template_type in MASTER_TEMPLATES
    is_tree = template_type == TEMPLATE_TREE and master is None
    tree_parent = tree_name = None
    if is_tree:
        tree_parent = next((c for c in gen_columns if c.id == table.get("tree_parent_column_id")), None)
        tree_name = next((c for c in gen_columns if c.id == table.get("tree_name_column_id")), None)
        if tree_parent is None or tree_name is None:
            raise TemplateError(f"树表 {table['table_name']} 的父编号或名字字段不存在，无法生成代码")
    ctx = GenContext(
        table=_Table(table),
        columns=gen_columns,
        primary_column=primary,
        simple_class_name=simple,
        simple_class_name_underline_case=to_underline_case(simple),
        class_name_var=lower_first(simple),
        simple_class_name_strike_case=strike,
        # 子表的接口挂在主表的 Controller 下，用主表的权限
        permission_prefix=master.permission_prefix if master is not None else f"{module_name}:{strike}",
        base_url=f"{master.base_url}/{strike}" if master is not None else f"/{module_name}/{strike}",
        db_type=db_type,
        parent_menu_id="${table.parentMenuId}" if parent_menu_id is None else str(parent_menu_id),
        functions=functions,
        primary_java_field=primary.java_field if primary is not None and primary.java_field else "id",
        master=master,
        join_column=join,
        join_strike_case="" if join is None else to_symbol_case(join.java_field, "-"),
        join_name="" if join is None else upper_first(join.java_field),
        many=many,
        field_name=lower_first(simple) + ("s" if many else ""),
        is_tree=is_tree,
        tree_parent_column=tree_parent,
        tree_name_column=tree_name,
        is_master=is_master,
        is_erp=is_master and template_type == TEMPLATE_MASTER_ERP,
        is_normal=is_master and template_type == TEMPLATE_MASTER_NORMAL,
        is_inner=is_master and template_type == TEMPLATE_MASTER_INNER,
        merges_subs=is_master and template_type in (TEMPLATE_MASTER_NORMAL, TEMPLATE_MASTER_INNER),
    )
    py = ctx.py = new_py_context(ctx)
    if is_master:
        for index, sub_table in enumerate(sub_tables):
            sub_columns = sub_columns_list[index] if index < len(sub_columns_list) else ()
            ctx.subs.append(new_context(db_type, sub_table, sub_columns, master=ctx))
        sub_pys = [sub.py for sub in ctx.subs if sub.py is not None]
        try:
            link_subs(py, sub_pys, merges=ctx.merges_subs, erp=ctx.is_erp)
        except ValueError as exc:
            raise TemplateError(str(exc)) from exc
    return ctx


# ---------- 文件清单与生成 ----------


@dataclass(frozen=True, slots=True)
class _GenTemplate:
    name: str
    # Java 对应的模板路径：prettyCode 按它判断（Python 文件为空，改为语法检查）
    vm_path: str = ""

    def path(self, ctx: GenContext, sub: GenContext | None = None) -> str:
        """生成文件的路径；sub 为主子表的当前子表（子表的表单、列表组件）。"""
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
        # CodegenEngine#vue3FilePath：`yudao-ui-${sceneEnum.basePackage}-{vue3|vben}/src/`（admin 或 app）
        scene = "app" if table["scene"] == SCENE_APP else "admin"
        ui = "vben" if self.name.startswith("vben2/") else "vue3"
        root = f"yudao-ui-{scene}-{ui}/src/"
        views = f"views/{module}/{business}/"
        if sub is not None:
            suffix = "List.vue" if self.name == "vue3/list_sub.vue.j2" else "Form.vue"
            return f"{root}{views}components/{sub.simple_class_name}{suffix}"
        return (
            root
            + {
                "vben2/data.ts.j2": f"{views}{ctx.class_name_var}.data.ts",
                "vben2/index.vue.j2": f"{views}index.vue",
                "vben2/form.vue.j2": f"{views}{ctx.simple_class_name}Modal.vue",
                "vben2/api.ts.j2": f"api/{module}/{business}/index.ts",
                "vue3/index.vue.j2": f"{views}index.vue",
                "vue3/form.vue.j2": f"{views}{ctx.simple_class_name}Form.vue",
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
VBEN2_TEMPLATES = (
    _GenTemplate("vben2/data.ts.j2", "codegen/vue3_vben/views/data.ts.vm"),
    _GenTemplate("vben2/index.vue.j2", "codegen/vue3_vben/views/index.vue.vm"),
    _GenTemplate("vben2/form.vue.j2", "codegen/vue3_vben/views/form.vue.vm"),
    _GenTemplate("vben2/api.ts.j2", "codegen/vue3_vben/api/api.ts.vm"),
)
VUE3_TEMPLATES = (
    _GenTemplate("vue3/index.vue.j2", "codegen/vue3/views/index.vue.vm"),
    _GenTemplate("vue3/form.vue.j2", "codegen/vue3/views/form.vue.vm"),
    _GenTemplate("vue3/api.ts.j2", "codegen/vue3/api/api.ts.vm"),
)
# 主子表的子表组件（generateSubCode，逐个子表生成）：表单组件与列表组件，按主表模板取 Java 的模板路径；MASTER_INNER 的
# form_sub_inner、list_sub_inner 在 Java 里直接引用 form_sub_normal、list_sub_erp
_COMPONENTS = "codegen/vue3/views/components/"
SUB_FORM_TEMPLATES = {
    TEMPLATE_MASTER_NORMAL: _GenTemplate("vue3/form_sub_normal.vue.j2", _COMPONENTS + "form_sub_normal.vue.vm"),
    TEMPLATE_MASTER_INNER: _GenTemplate("vue3/form_sub_normal.vue.j2", _COMPONENTS + "form_sub_inner.vue.vm"),
    TEMPLATE_MASTER_ERP: _GenTemplate("vue3/form_sub_erp.vue.j2", _COMPONENTS + "form_sub_erp.vue.vm"),
}
SUB_LIST_TEMPLATES = {
    TEMPLATE_MASTER_INNER: _GenTemplate("vue3/list_sub.vue.j2", _COMPONENTS + "list_sub_inner.vue.vm"),
    TEMPLATE_MASTER_ERP: _GenTemplate("vue3/list_sub.vue.j2", _COMPONENTS + "list_sub_erp.vue.vm"),
}


def supports_template(table: Mapping[str, Any]) -> bool:
    """支持的组合：Vue3 Element Plus、Vben2，单表、树表、子表单独生成与主子表的三种主表模板。"""
    fronts = (FRONT_TYPE_VUE3_ELEMENT_PLUS, FRONT_TYPE_VUE3_VBEN2_ANTD_SCHEMA)
    templates = (TEMPLATE_ONE, TEMPLATE_TREE, TEMPLATE_SUB, *MASTER_TEMPLATES)
    return table["front_type"] in fronts and table["template_type"] in templates


def _plan(ctx: GenContext) -> list[tuple[_GenTemplate, GenContext | None]]:
    """CodegenEngine#execute 的文件顺序：后端（主表的各文件里带上子表）、sql/sql.sql、index.vue、主表表单，再逐个
    子表生成表单组件、列表组件，最后 api 的 index.ts。"""
    plan: list[tuple[_GenTemplate, GenContext | None]] = [(item, None) for item in SERVER_TEMPLATES]
    if ctx.table["front_type"] == FRONT_TYPE_VUE3_VBEN2_ANTD_SCHEMA:
        return plan + [(item, None) for item in VBEN2_TEMPLATES]
    vue_index, vue_form, vue_api = VUE3_TEMPLATES
    plan += [(vue_index, None), (vue_form, None)]
    template_type = ctx.table["template_type"]
    for components in (SUB_FORM_TEMPLATES, SUB_LIST_TEMPLATES):
        component = components.get(template_type) if ctx.is_master else None
        if component is not None:
            plan += [(component, sub) for sub in ctx.subs]
    plan.append((vue_api, None))
    return plan


def execute(
    db_type: str,
    table: Mapping[str, Any],
    columns: Sequence[Mapping[str, Any]],
    sub_tables: Sequence[Mapping[str, Any]] = (),
    sub_columns_list: Sequence[Sequence[Mapping[str, Any]]] = (),
) -> list[GenFile]:
    """CodegenEngine#execute：先后端（Python 代替 Java）与 sql/sql.sql，再前端。主表模板时 sub_tables、sub_columns_list
    为各子表及其字段（其它模板类型不使用）：子表的 Python 代码生成在主表的包里，Vue 的子表组件以主表的变量加 sub（当前
    子表）渲染。路径重复时报错（registerGeneratedSource）；生成的 Python 不是合法代码时报错。"""
    if not supports_template(table):
        raise UnsupportedTemplateError("暂不支持该前端类型或模板类型")
    if table["template_type"] in MASTER_TEMPLATES:
        ctx = new_context(db_type, table, columns, sub_tables, sub_columns_list)
    else:
        ctx = new_context(db_type, table, columns)
    variables = ctx.variables()
    files: list[GenFile] = []
    seen: dict[str, str] = {}
    for item, sub in _plan(ctx):
        path = item.path(ctx, sub)
        source = item.name if sub is None else f"{item.name}[{sub.table['table_name']}]"
        if path in seen:
            raise TemplateError(f"生成文件路径重复：{path}，来源模板：{seen[path]}、{source}")
        seen[path] = source
        code = template(item.name).render(variables if sub is None else {**variables, "sub": sub})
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
