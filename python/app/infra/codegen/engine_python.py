"""生成 Python 后端代码时每个字段的类型与转换，代替 Java 的 DO、VO、Mapper 模板（取舍同 Go 参照 `engine_go.go`）。

类型对应：Long → int（Int64）；Integer、Short、Byte → int（Int32）；Boolean → bool（库里 `Bit`）；LocalDateTime、Date
→ datetime（`DateTime`，库里 `LocalDateTime()`，响应为毫秒时间戳）；LocalDate → date（`LocalDate`，库里 `Date`，响应
`[年,月,日]`）；LocalTime → time（`LocalTime`，库里 `Time`，响应 `[时,分(,秒(,纳秒))]`）；BigDecimal → 请求在绑定时
按 Jackson 转成 Decimal（`JavaDecimal`，库里 `Numeric`），响应按 BigDecimal#toString 的数字文本；Double、Float 写入同
BigDecimal，响应为 float；String 与其它类型 → str；多选字段（CodegenHelper#isCollection）→ JSON 数组文本（Long、
Integer 的请求按 `Int64List` 读取，String 按 `NullableStringList`，null 成员原位保留）。主键一律按 Long 生成。

BaseDO 与租户的列（tenant_id、creator、create_time、updater、update_time、deleted）按表里的物理列名识别，只在表里
有这些列时生成：没有 tenant_id 的表不按租户过滤（相当于 Java 把表配进 yudao.tenant.ignore-tables），没有 deleted 的
表物理删除，审计列只写表里有的。字段编辑里改了这些列的 Java 属性名（如 tenantId 改成 tenantNo）只影响 VO 的 JSON 名，
租户条件、逻辑删除与审计写入照旧（Java 生成的 DO 固定继承 BaseDO，租户拦截器按表名加条件，同样不随属性名变化）。

生成的代码按本仓库的分层：models（表与列的转换）、schemas（VO）、repository、service、router 与
error_code；导入语句由这里按 ruff isort 的规则排好。
"""

from __future__ import annotations

import keyword
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pydantic import BaseModel
from pydantic.alias_generators import to_camel

from app.infra.codegen.builder import SCENE_APP
from app.infra.codegen.naming import to_underline_case, upper_first

if TYPE_CHECKING:
    from app.infra.codegen.engine import GenColumn, GenContext

LINE_LENGTH = 120
# BaseDO 与租户字段：表里有同名列时在 models 里生成，属性名同列名
BASE_COLUMN_TYPES = {
    "tenant_id": "BigInteger",
    "creator": "String(64)",
    "create_time": "LocalDateTime()",
    "updater": "String(64)",
    "update_time": "LocalDateTime()",
    "deleted": "Deleted()",
}
BASE_COLUMNS = tuple(BASE_COLUMN_TYPES)
_RESERVED = frozenset(dir(BaseModel)) | {"page", "metadata", "table"}


def py_str(text: str) -> str:
    """Python 字符串字面量：反斜杠、引号、控制字符、代理项与不可打印字符转义，其余原样保留。同 ruff format 用双引号，
    双引号比单引号多时改用单引号。"""
    quote = "'" if text.count('"') > text.count("'") else '"'
    out = [quote]
    for ch in text:
        code = ord(ch)
        if ch in (quote, "\\"):
            out.append("\\" + ch)
        elif ch in "\n\r\t":
            out.append({"\n": "\\n", "\r": "\\r", "\t": "\\t"}[ch])
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\x{code:02x}")
        elif 0xD800 <= code <= 0xDFFF or not (ch.isprintable() or ch == " "):
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
        else:
            out.append(ch)
    out.append(quote)
    return "".join(out)


def py_comment(text: str) -> str:
    """注释与文档字符串里的文案：换行换成空格，反斜杠与双引号换成全角，控制字符、代理项与不可打印字符换成 `?`。"""
    out = []
    for ch in text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ").replace("\t", " "):
        if ch == "\\":
            out.append("＼")
        elif ch == '"':
            out.append("＂")
        elif 0xD800 <= ord(ch) <= 0xDFFF or not (ch.isprintable() or ch == " "):
            out.append("?")
        else:
            out.append(ch)
    return "".join(out).strip()


def line_comment(text: str) -> str:
    """行尾注释（文案为空时不写）。"""
    comment = py_comment(text)
    return f"  # {comment}" if comment else ""


def py_identifier(name: str, *, reserved: frozenset[str] = frozenset()) -> str:
    """合法、不与关键字和保留名冲突的 Python 标识符：非法字符换成下划线，冲突时加下划线后缀。"""
    text = "".join(ch if ("a" + ch).isidentifier() else "_" for ch in name) or "_"
    if not text.isidentifier():
        text = "_" + text
    if keyword.iskeyword(text) or keyword.issoftkeyword(text) or text in reserved:
        text += "_"
    return text


def py_package_segment(name: str, fallback: str) -> str:
    """生成包路径的一段（模块名、业务名）：为空时用 fallback，非法字符换成下划线，关键字加下划线后缀（软关键字可作包名，
    保留原样）。"""
    text = "".join(ch if ("a" + ch).isidentifier() else "_" for ch in name or fallback)
    if not text.isidentifier():
        text = "_" + text
    return text + "_" if keyword.iskeyword(text) else text


def _name_type(name: str) -> int:
    """ruff isort 的 order-by-type：常量（全大写）、类（首字母大写）、其余。"""
    if len(name) > 1 and name.isupper():
        return 0
    return 1 if name[:1].isupper() else 2


def from_import(module: str, names: Iterable[str]) -> str:
    ordered = sorted(set(names), key=lambda name: (_name_type(name), name.lower(), name))
    line = f"from {module} import {', '.join(ordered)}"
    if len(line) <= LINE_LENGTH:
        return line
    return f"from {module} import (\n" + "".join(f"    {name},\n" for name in ordered) + ")"


def import_section(*groups: dict[str, set[str]]) -> str:
    """按标准库、第三方、本仓库分组，组间空一行；`import x`（名字集合为空）排在 `from x import` 之前。"""
    blocks = []
    for group in groups:
        modules = [module for module, names in group.items() if names is not None]
        plain = sorted(module for module in modules if not group[module])
        froms = sorted((module for module in modules if group[module]), key=str.lower)
        lines = [f"import {module}" for module in plain] + [from_import(module, group[module]) for module in froms]
        if lines:
            blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _kind(java_type: str) -> str:
    if java_type == "Long":
        return "long"
    if java_type in ("Integer", "Short", "Byte"):
        return "int"
    if java_type == "Boolean":
        return "bool"
    if java_type in ("LocalDateTime", "Date"):
        return "time"
    if java_type == "LocalDate":
        return "date"
    if java_type == "LocalTime":
        return "clock"
    if java_type == "BigDecimal":
        return "decimal"
    if java_type in ("Double", "Float"):
        return "double"
    return "string"


# kind → (请求的类型, Java 类型标记, 响应的类型, 列类型)
_SCALARS = {
    "long": ("int | None", "Int64", "int | None", "BigInteger"),
    "int": ("int | None", "Int32", "int | None", "Integer"),
    "bool": ("bool | None", "", "bool | None", "Bit()"),
    "time": ("datetime | None", "DateTime", "datetime | None", "LocalDateTime()"),
    "date": ("date | None", "LocalDate", "date | None", "Date"),
    "clock": ("time | None", "LocalTime", "time | None", "Time"),
    # BigDecimal、Double、Float 的请求在绑定时转成 Decimal（空白为 null，@NotNull 看转换后的值，同 Jackson）
    "decimal": ("Decimal | None", "JavaDecimal", "Decimal | None", "Numeric()"),
    "double": ("Decimal | None", "JavaDecimal", "float | None", "Numeric()"),
    "string": ("str | None", "", "str | None", "Text"),
}
# 区间（BETWEEN）查询：kind → (查询的类型, QueryBinder 方法)
_RANGES = {
    "time": ("TimeRange", "time_range"),
    "date": ("DateRange", "date_range"),
    "clock": ("ClockRange", "local_time_range"),
}


@dataclass(slots=True)
class PyColumn:
    """一个字段在 Python 代码里的写法。"""

    attr: str
    # 属性名按 camelCase 推不出 Java 属性名时显式写 alias
    alias: str | None
    base: bool
    kind: str
    model_type: str
    req_annotation: str
    resp_type: str
    to_model: str
    from_row: str
    query_type: str = ""
    query_bind: str = ""
    condition: str = ""
    primary: bool = False

    @property
    def resp_annotation(self) -> str:
        if self.alias is None:
            return self.resp_type
        return f"Annotated[{self.resp_type}, Field(alias={py_str(self.alias)})]"


def is_base_column(c: GenColumn) -> bool:
    """BaseDO 与租户字段按物理列名判定（列名与 BASE_COLUMNS 完全相同），不看可编辑的 Java 属性名：属性名只决定 VO 的
    JSON 名，租户条件与逻辑删除跟着表里实际的列走。此前要求属性名也是标准写法，改名后会丢掉租户条件、改成物理删除。"""
    return c.column_name in BASE_COLUMN_TYPES


def new_py_column(c: GenColumn, attr: str) -> PyColumn:
    kind = _kind(c.java_type)
    alias = None if to_camel(attr) == c.java_field else c.java_field
    key = py_str(c.column_name)
    column = PyColumn(attr, alias, is_base_column(c), kind, "", "", "", f"req.{attr}", f"row[{key}]")
    meta = [] if alias is None else [f"Field(alias={py_str(alias)})"]
    if c.is_collection:
        column.model_type, column.to_model, column.from_row = (
            "Text",
            f"encode_list(req.{attr})",
            f"decode_list(row[{key}])",
        )
        if kind == "string":
            base, column.resp_type = "list[str | None] | None", "list[str | None] | None"
            meta = [*meta, "NullableStringList"]
        else:
            base, column.resp_type, meta = "list[int | None] | None", "list[int | None] | None", [*meta, "Int64List"]
    else:
        base, marker, column.resp_type, column.model_type = _SCALARS[kind]
        if marker:
            meta.append(marker)
    # SaveReqVO：非空且非主键时，字符串与集合 @NotEmpty，其余 @NotNull
    if not c.nullable and not c.primary_key:
        rule = "NotEmpty" if c.java_type == "String" or c.is_collection else "NotNull"
        meta.append(f"{rule}({py_str(c.column_comment + '不能为空')})")
    column.req_annotation = f"Annotated[{base}, {', '.join(meta)}]" if meta else base
    _query(c, column)
    return column


def _query(c: GenColumn, column: PyColumn) -> None:
    """分页查询条件（Java mapper.vm 的 listCondition 宏与 LambdaQueryWrapperX）。"""
    name = py_str(c.java_field)
    target = f"table.c[{py_str(c.column_name)}]"
    value = f"req.{column.attr}"
    binders = {
        "int": ("int | None", "int32"),
        "long": ("int | None", "int64"),
        "bool": ("bool | None", "boolean"),
        # 没有 @DateTimeFormat 的非区间条件：Spring 只认 ISO 写法
        "time": ("datetime | None", "local_date_time"),
        "date": ("date | None", "local_date"),
        "clock": ("time | None", "local_time"),
        "decimal": ("Decimal | None", "decimal"),
        "double": ("Decimal | None", "double"),
    }
    query_type, method = binders.get(column.kind, ("str | None", "string"))
    bind = f"binder.{method}({name})"
    if column.kind == "double" and c.java_type == "Float":
        bind = f"binder.double({name}, {py_str('java.lang.Float')})"
    condition = c.list_operation_condition
    # 多选字段按元素查询：整数与布尔照常转换，其余按字符串（JSON 数组文本里的字符串元素）
    if condition == "LIKE" or (c.is_collection and column.kind not in ("int", "long", "bool")):
        query_type, bind = "str | None", f"binder.string({name})"
    column.query_type, column.query_bind = query_type, bind
    if c.is_collection:
        negate = "True" if condition == "!=" else "False"
        column.condition = f"json_array_contains_if_present({target}, {value}, negate={negate})"
    elif condition == "BETWEEN" and column.kind in _RANGES:
        range_type, method = _RANGES[column.kind]
        column.query_type, column.query_bind = range_type, f"binder.{method}({name})"
        column.condition = f"between_if_present({target}, *{value})"
    elif condition in ("=", "BETWEEN"):
        # 非时间字段的范围查询首版按相等处理（同 Go 参照）
        column.condition = f"eq_if_present({target}, {value})"
    elif condition == "!=":
        column.condition = f"ne_if_present({target}, {value})"
    elif condition in (">", ">=", "<", "<="):
        column.condition = f"compare_if_present({target}, {py_str(condition)}, {value})"
    elif condition == "LIKE":
        column.condition = f"like_if_present({target}, {value})"


def base_resp_type(column_name: str) -> str:
    """BaseDO 与租户字段在 RespVO 里的类型（按物理列名）。"""
    if column_name in ("create_time", "update_time"):
        return "datetime | None"
    if column_name == "tenant_id":
        return "int"
    if column_name == "deleted":
        return "bool"
    return "str | None"


@dataclass(slots=True)
class PyContext:
    """Python 模板的包级信息与各文件的导入。"""

    package: str
    klass: str
    method: str
    error_not_exists: str
    admin_scene: bool
    pk_column: str = "id"
    pk_attr: str = "id"
    pk_alias: str | None = None
    columns: dict[int, PyColumn] = field(default_factory=dict)
    model_columns: list[GenColumn] = field(default_factory=list)
    save_columns: list[GenColumn] = field(default_factory=list)
    resp_columns: list[GenColumn] = field(default_factory=list)
    page_columns: list[GenColumn] = field(default_factory=list)
    # 表里有的 BaseDO 与租户列（按 BASE_COLUMNS 的顺序）
    base_columns: list[str] = field(default_factory=list)
    # 包路径各段在磁盘上的目录名（与 package 一致）
    module_dir: str = ""
    business_dir: str = ""

    @property
    def has_tenant(self) -> bool:
        return "tenant_id" in self.base_columns

    @property
    def has_deleted(self) -> bool:
        return "deleted" in self.base_columns

    def base_column_type(self, name: str) -> str:
        return BASE_COLUMN_TYPES[name]

    def col(self, column: GenColumn) -> PyColumn:
        return self.columns[id(column)]

    def access(self, permission_prefix: str, op: str) -> str:
        """管理后台按权限码，用户 App 只要求登录（Java app 控制器不带 @PreAuthorize）。"""
        if self.admin_scene:
            return f"require_permission({py_str(permission_prefix + ':' + op)})"
        return "AUTHENTICATED"

    def resp_type(self, c: GenColumn) -> str:
        column = self.col(c)
        if column.primary:
            return "int" if self.pk_alias is None else f"Annotated[int, Field(alias={py_str(self.pk_alias)})]"
        if column.base:
            base = base_resp_type(c.column_name)
            return base if column.alias is None else f"Annotated[{base}, Field(alias={py_str(column.alias)})]"
        return column.resp_annotation

    def resp_value(self, c: GenColumn) -> str:
        column = self.col(c)
        if column.primary:
            return f"row[{py_str(self.pk_column)}]"
        if column.base:
            return f"row[{py_str(c.column_name)}]"
        return column.from_row

    def uses(self, columns: Iterable[GenColumn], text: str, attr: str = "condition") -> bool:
        return any(text in getattr(self.col(c), attr) for c in columns)

    @property
    def has_collection(self) -> bool:
        return any(c.is_collection for c in self.model_columns)

    # ---------- 各文件的导入 ----------

    @property
    def models_imports(self) -> str:
        column_types = [self.col(c).model_type for c in self.model_columns]
        column_types += [BASE_COLUMN_TYPES[name] for name in self.base_columns]
        types = {text.partition("(")[0] for text in column_types}
        stdlib: dict[str, set[str]] = {}
        first: dict[str, set[str]] = {}
        db = types & {"Bit", "Deleted", "LocalDateTime"}
        if db:
            first["app.framework.db"] = db
        if self.has_collection:
            stdlib |= {"json": set(), "typing": {"Any"}}
        sqlalchemy = {"BigInteger", "Column", "MetaData", "Table"}
        sqlalchemy |= types & {"Date", "Integer", "Numeric", "String", "Text", "Time"}
        return import_section(stdlib, {"sqlalchemy": sqlalchemy}, first)

    @property
    def schemas_imports(self) -> str:
        save = [self.col(c).req_annotation for c in self.save_columns]
        resp = [self.resp_type(c) for c in self.resp_columns]
        query = [self.col(c).query_type for c in self.page_columns]
        texts = save + resp + query
        stdlib: dict[str, set[str]] = {"dataclasses": {"dataclass"}, "typing": {"Annotated"}}
        temporal = {name for name in ("date", "datetime", "time") if any(re.search(rf"\b{name}\b", t) for t in texts)}
        if temporal:
            stdlib["datetime"] = temporal
        if any("Decimal" in text for text in texts):
            stdlib["decimal"] = {"Decimal"}
        third: dict[str, set[str]] = {"sqlalchemy": {"RowMapping"}}
        if self.pk_alias is not None or any("Field(" in text for text in save + resp):
            third["pydantic"] = {"Field"}
        markers = {"Int64"} | {
            name
            for name in (
                "DateTime",
                "Int32",
                "Int64List",
                "JavaDecimal",
                "LocalDate",
                "LocalTime",
                "NullableStringList",
            )
            if any(name in text for text in save)
        }
        first: dict[str, set[str]] = {
            "app.framework.page": {"PageParam"},
            "app.framework.web.request": markers | {"ReqModel"},
            "app.framework.web.result": {"RespModel"},
        }
        rules = {name for name in ("NotEmpty", "NotNull") if any(f"{name}(" in text for text in save)}
        if rules:
            first["app.framework.web.validation"] = rules
        ranges: set[str] = {name for name in ("ClockRange", "DateRange", "TimeRange") if name in query}
        if ranges:
            first["app.framework.web.params"] = ranges
        if any("decode_list(" in self.resp_value(c) for c in self.resp_columns):
            first[self.package + ".models"] = {"decode_list"}
        return import_section(stdlib, third, first)

    @property
    def repository_helpers(self) -> list[str]:
        return [
            name
            for name in ("ne_if_present", "compare_if_present", "json_array_contains_if_present")
            if self.uses(self.page_columns, name + "(")
        ]

    @property
    def repository_imports(self) -> str:
        helpers = self.repository_helpers
        stdlib: dict[str, set[str]] = {
            "collections.abc": {"Sequence"},
            "datetime": {"datetime"},
            "typing": {"Any"},
        }
        if "json_array_contains_if_present" in helpers:
            stdlib["json"] = set()
        sqlalchemy = {"ColumnElement", "RowMapping", "Select", "insert", "select", "update"}
        if not self.has_deleted:
            sqlalchemy.add("delete")
        if helpers:
            sqlalchemy.add("true")
        if "json_array_contains_if_present" in helpers:
            sqlalchemy |= {"not_", "or_"}
        db = {"audit_values", "first_mapping", "insert_returning_id"} | ({"not_deleted"} if self.has_deleted else set())
        db |= {
            name
            for name in ("eq_if_present", "like_if_present", "between_if_present")
            if self.uses(self.page_columns, name + "(")
        }
        first: dict[str, set[str]] = {
            "app.framework.db": db,
            "app.framework.page": {"PageResult", "paginate"},
            "app.framework.tenant": {"TenantScope"},
            self.package + ".models": {"table"},
            self.package + ".schemas": {self.klass + "PageReqVO"},
        }
        return import_section(stdlib, {"sqlalchemy": sqlalchemy, "sqlalchemy.ext.asyncio": {"AsyncSession"}}, first)

    @property
    def service_imports(self) -> str:
        first: dict[str, set[str]] = {
            "app.framework.db": {"Database"},
            "app.framework.exception": {"ServiceException"},
            "app.framework.page": {"PageResult"},
            "app.framework.tenant": {"TenantScope"},
            self.package: {"repository"},
            self.package + ".error_code": {self.error_not_exists},
            self.package + ".schemas": {self.klass + "PageReqVO", self.klass + "SaveReqVO"},
        }
        if self.uses(self.save_columns, "encode_list(", "to_model"):
            first[self.package + ".models"] = {"encode_list"}
        stdlib: dict[str, set[str]] = {"collections.abc": {"Sequence"}, "typing": {"Any"}}
        third: dict[str, set[str]] = {"sqlalchemy": {"RowMapping"}, "sqlalchemy.ext.asyncio": {"AsyncSession"}}
        return import_section(stdlib, third, first)

    @property
    def router_imports(self) -> str:
        security = {"operator", "tenant_scope", "require_permission" if self.admin_scene else "AUTHENTICATED"}
        first: dict[str, set[str]] = {
            "app.framework.apilog.routes": {"Route"},
            "app.framework.web.params": {"QueryBinder", "required_long", "required_long_list"},
            "app.framework.web.request": {"Params", "bind_json"},
            "app.framework.web.result": {"success"},
            "app.framework.web.routing": {"RouteGroup"},
            "app.framework.web.security": security,
            self.package + ".schemas": {self.klass + name for name in ("PageReqVO", "RespVO", "SaveReqVO")},
            self.package + ".service": {self.klass + "Service"},
        }
        third = {"starlette.requests": {"Request"}, "starlette.responses": {"Response"}}
        return import_section({}, third, first)


def _attrs(columns: list[GenColumn]) -> list[str]:
    """各字段的 Python 属性名：Java 属性名的下划线写法。以下划线开头的属性名去掉前导下划线（Pydantic 把它们当私有
    属性，不参与绑定与输出），由显式 alias 对应 Java 属性名；与其它字段重名时加下划线后缀。"""
    natural = {to_underline_case(c.java_field) for c in columns if not c.java_field.startswith("_")}
    taken = {"id", *BASE_COLUMNS, *natural}
    attrs = []
    for c in columns:
        snake = to_underline_case(c.java_field)
        if c.java_field.startswith("_"):
            attr = py_identifier(snake.lstrip("_") or "field", reserved=_RESERVED)
            while attr in taken:
                attr += "_"
            taken.add(attr)
        else:
            attr = py_identifier(snake, reserved=_RESERVED)
        attrs.append(attr)
    return attrs


def new_py_context(ctx: GenContext) -> PyContext:
    klass = upper_first(ctx.simple_class_name)
    if not klass[:1].isupper():
        klass = "X" + klass
    module_dir = py_package_segment(ctx.table["module_name"], "module")
    business_dir = py_package_segment(ctx.table["business_name"], ctx.simple_class_name_underline_case.lower())
    py = PyContext(
        package=f"app.{module_dir}.{business_dir}",
        module_dir=module_dir,
        business_dir=business_dir,
        klass=py_identifier(klass),
        method=py_identifier(ctx.simple_class_name_underline_case.lower()),
        error_not_exists=py_identifier(ctx.simple_class_name_underline_case.upper() + "_NOT_EXISTS"),
        admin_scene=ctx.table["scene"] != SCENE_APP,
    )
    for c, attr in zip(ctx.columns, _attrs(ctx.columns), strict=True):
        py.columns[id(c)] = new_py_column(c, attr)
    present = {c.column_name for c in ctx.columns if py.col(c).base and c is not ctx.primary_column}
    py.base_columns = [name for name in BASE_COLUMNS if name in present]
    used = {"id", *py.base_columns}
    # 改过属性名的固定列：属性名也占住，后面的普通字段不能再用
    used |= {py.col(c).attr for c in ctx.columns if py.col(c).base and c is not ctx.primary_column}
    primary = ctx.primary_column
    if primary is not None:
        column = py.col(primary)
        column.primary = True
        py.pk_column = primary.column_name
        if column.attr not in BASE_COLUMNS:
            py.pk_attr = column.attr
        py.pk_alias = None if to_camel(py.pk_attr) == primary.java_field else primary.java_field
        used.add(py.pk_attr)
    for c in ctx.columns:
        column = py.col(c)
        if column.base or c is primary:
            if c.list_operation_result:
                py.resp_columns.append(c)
            if c.list_operation:
                py.page_columns.append(c)
            continue
        if column.attr in used:
            continue  # 与固定字段或前面的字段重名（如没有主键标记的 id 列）
        used.add(column.attr)
        py.model_columns.append(c)
        if c.create_operation or c.update_operation:
            py.save_columns.append(c)
        if c.list_operation_result:
            py.resp_columns.append(c)
        if c.list_operation:
            py.page_columns.append(c)
    return py
