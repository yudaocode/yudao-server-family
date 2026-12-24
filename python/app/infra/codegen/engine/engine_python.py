"""生成 Python 后端代码时每个字段的类型与转换，代替 Java 的 DO、VO、Mapper 模板（取舍同 Go 参照 `engine_go.go`）。

类型对应：Long → int（Int64）；Integer → int（Int32）；Short、Byte → int（`Int16`、`Int8`，按 Jackson 与 Spring 的
窄类型范围绑定，库里 `SmallInteger`，评审 R1-GLM-01）；Boolean → bool（库里 `Bit`）；LocalDateTime、Date
→ datetime（`DateTime`，库里 `LocalDateTime()`，响应为毫秒时间戳）；LocalDate → date（`LocalDate`，库里 `Date`，响应
`[年,月,日]`）；LocalTime → time（`LocalTime`，库里 `Time`，响应 `[时,分(,秒(,纳秒))]`）；BigDecimal → 请求在绑定时
按 Jackson 转成 Decimal（`JavaDecimal`，库里 `Numeric`），响应按 BigDecimal#toString 的数字文本；Double、Float →
float（`JavaDouble`、`JavaFloat`，Float 舍入到单精度，越界为 Infinity；库里同名列类型，MySQL 拒绝非有限数）；
String 与其它类型 → str；多选字段（CodegenHelper#isCollection）→ JSON 数组文本（Long、
Integer 的请求按 `Int64List` 读取，String 按 `NullableStringList`，null 成员原位保留）。主键一律按 Long 生成。

BaseDO 与租户的列（tenant_id、creator、create_time、updater、update_time、deleted）按表里的物理列名识别，只在表里
有这些列时生成：没有 tenant_id 的表不按租户过滤（相当于 Java 把表配进 yudao.tenant.ignore-tables），没有 deleted 的
表物理删除，审计列只写表里有的。字段编辑里改了这些列的 Java 属性名（如 tenantId 改成 tenantNo）只影响 VO 的 JSON 名，
租户条件、逻辑删除与审计写入照旧（Java 生成的 DO 固定继承 BaseDO，租户拦截器按表名加条件，同样不随属性名变化）。
MySQL 的列名不分大小写，`TENANT_ID`、`Deleted` 这样的物理列同样按固定列（Java 导入时 javaField 为 tenantId、deleted，
SQL 里的 `tenant_id`、`deleted` 在 MySQL 上命中这些列），表映射里用物理列名、以标准名作 SQLAlchemy 的 key；PostgreSQL
的带引号大写列与 `tenant_id` 是不同的列，只认完全相同的列名；Oracle 的列名默认全大写，认全大写与全小写。

每个字段的 Python 属性名不重复，也不等于别的字段的 JSON 名（VO 开着 populate_by_name，会按名字串值）：两个 Java 属性名
归一化后相同（`userName` 与 `user_name`），或改名后与主键、其它固定列相同时加下划线后缀，JSON 名由 alias 保持原 Java
属性名；不因重名丢掉字段（细则见 `_attrs`）。

生成的代码按本仓库的分层：models（表与列的转换）、schemas（VO）、repository、service、router 与
error_code；导入语句由这里按 ruff isort 的规则排好。
"""

from __future__ import annotations

import keyword
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pydantic import BaseModel
from pydantic.alias_generators import to_camel

from app.infra.codegen.meta import to_underline_case, upper_first
from app.infra.enums import SCENE_APP

if TYPE_CHECKING:
    from app.infra.codegen.engine.engine import GenColumn, GenContext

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


def _identifier_text(name: str) -> str:
    """按 Python 解析器实际使用的写法（标识符按 NFKC 归一化：`ofﬁce` 与 `office` 是同一个名字）得到合法标识符，非法
    字符换成下划线。生成代码里直接写归一化后的名字，重名判断与解析器一致。"""
    text = "".join(ch if ("a" + ch).isidentifier() else "_" for ch in unicodedata.normalize("NFKC", name))
    text = unicodedata.normalize("NFKC", text) or "_"
    return text if text.isidentifier() else "_" + text


def py_identifier(name: str, *, reserved: frozenset[str] = frozenset()) -> str:
    """合法、不与关键字和保留名冲突的 Python 标识符（NFKC 归一化后的写法）：非法字符换成下划线，冲突时加下划线后缀。"""
    text = _identifier_text(name)
    if keyword.iskeyword(text) or keyword.issoftkeyword(text) or text in reserved:
        text += "_"
    return text


def py_package_segment(name: str, fallback: str) -> str:
    """生成包路径的一段（模块名、业务名）：为空时用 fallback，NFKC 归一化（import 语句按归一化后的名字找目录），非法
    字符换成下划线，关键字加下划线后缀（软关键字可作包名，保留原样）。"""
    text = _identifier_text(name or fallback)
    return text + "_" if keyword.iskeyword(text) else text


def _name_type(name: str) -> int:
    """ruff isort 的 order-by-type：常量（全大写）、类（首字母大写）、其余。"""
    if len(name) > 1 and name.isupper():
        return 0
    return 1 if name[:1].isupper() else 2


def _natural(text: str) -> tuple[str | int, ...]:
    """ruff isort 的自然排序：数字段按数值比较（`Int8` 在 `Int16` 之前）。re.split 的结果总是文本、数字交替，
    同一位置的类型一致。"""
    return tuple(int(part) if part.isdecimal() else part for part in re.split(r"([0-9]+)", text))


def from_import(module: str, names: Iterable[str]) -> str:
    ordered = sorted(set(names), key=lambda name: (_name_type(name), _natural(name.lower()), name))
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
    if java_type == "Integer":
        return "int"
    if java_type == "Short":
        return "short"
    if java_type == "Byte":
        return "byte"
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
    # Short、Byte 按 Jackson 的窄类型范围绑定（评审 R1-GLM-01），越界不进库
    "short": ("int | None", "Int16", "int | None", "SmallInteger"),
    "byte": ("int | None", "Int8", "int | None", "SmallInteger"),
    "bool": ("bool | None", "", "bool | None", "Bit()"),
    "time": ("datetime | None", "DateTime", "datetime | None", "LocalDateTime()"),
    "date": ("date | None", "LocalDate", "date | None", "Date"),
    "clock": ("time | None", "LocalTime", "time | None", "Time"),
    # BigDecimal 的请求在绑定时转成 Decimal，Double、Float 转成 float（空白为 null，@NotNull 看转换后的值，同
    # Jackson）；Float 的标记与列类型见 new_py_column
    "decimal": ("Decimal | None", "JavaDecimal", "Decimal | None", "Numeric()"),
    "double": ("float | None", "JavaDouble", "float | None", "JavaDouble()"),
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
    # BaseDO 与租户字段的标准列名（tenant_id 等），普通字段为空串
    base_name: str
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
    def base(self) -> bool:
        return self.base_name != ""

    @property
    def query_param_type(self) -> str:
        """OpenAPI 描述请求串，日期时间按字符串传，区间接收同名的多个值。"""
        if self.query_type.endswith("Range"):
            return "list[str] | None"
        if self.query_type in {"date | None", "datetime | None", "time | None"}:
            return "str | None"
        if self.query_type == "Decimal | None":
            return "float | None"
        return self.query_type

    @property
    def resp_annotation(self) -> str:
        if self.alias is None:
            return self.resp_type
        return f"Annotated[{self.resp_type}, Field(alias={py_str(self.alias)})]"


def base_column_name(c: GenColumn, db_type: str) -> str:
    """BaseDO 与租户字段按物理列名判定，返回标准列名（不是固定列时为空串），不看可编辑的 Java 属性名：属性名只决定
    VO 的 JSON 名，租户条件与逻辑删除跟着表里实际的列走。MySQL 的列名不分大小写，按 ASCII 忽略大小写比较
    （`TENANT_ID`、`Deleted`）；Oracle 把不带引号的名字转成大写，认全大写与全小写（生成的 SQL 都不带引号），混合大小写
    是另一列；其它库要求完全相同（PostgreSQL 的 `"TENANT_ID"` 是另一列，Java 的 SQL 写 `tenant_id` 也命中不了它）。"""
    name = c.column_name
    if name.isascii() and (db_type == "MYSQL" or (db_type == "ORACLE" and name.isupper())):
        name = name.lower()
    return name if name in BASE_COLUMN_TYPES else ""


def new_py_column(c: GenColumn, attr: str, base_name: str = "", *, validate: bool = True) -> PyColumn:
    """validate 为 False 时请求不带 @NotNull、@NotEmpty（主子表的子表：Java 按 SubDO 绑定请求体，不做参数校验）。"""
    kind = _kind(c.java_type)
    alias = None if to_camel(attr) == c.java_field else c.java_field
    key = py_str(c.column_name)
    column = PyColumn(attr, alias, base_name, kind, "", "", "", f"req.{attr}", f"row[{key}]")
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
        if c.java_type == "Float":
            # 请求按 Float.parseFloat 舍入到单精度，写库与读出按单精度（app.framework.db.JavaFloat）
            marker, column.model_type = "JavaFloat", "JavaFloat()"
        if marker:
            meta.append(marker)
    # SaveReqVO：非空且非主键时，字符串与集合 @NotEmpty，其余 @NotNull
    if validate and not c.nullable and not c.primary_key:
        rule = "NotEmpty" if c.java_type == "String" or c.is_collection else "NotNull"
        meta.append(f"{rule}({py_str(c.column_comment + '不能为空')})")
    column.req_annotation = f"Annotated[{base}, {', '.join(meta)}]" if meta else base
    _query(c, column)
    return column


def _query(c: GenColumn, column: PyColumn) -> None:
    """分页查询条件（Java mapper.vm 的 listCondition 宏与 LambdaQueryWrapperX）。"""
    name = py_str(c.java_field)
    # 固定列在表映射里以标准名作 key（物理列名在 MySQL 上可能是大写）
    target = f"table.c[{py_str(column.base_name or c.column_name)}]"
    value = f"req.{column.attr}"
    binders = {
        "int": ("int | None", "int32"),
        "short": ("int | None", "int16"),
        "byte": ("int | None", "int8"),
        "long": ("int | None", "int64"),
        "bool": ("bool | None", "boolean"),
        # 没有 @DateTimeFormat 的非区间条件：Spring 只认 ISO 写法
        "time": ("datetime | None", "local_date_time"),
        "date": ("date | None", "local_date"),
        "clock": ("time | None", "local_time"),
        "decimal": ("Decimal | None", "decimal"),
        "double": ("float | None", "double"),
    }
    query_type, method = binders.get(column.kind, ("str | None", "string"))
    bind = f"binder.{method}({name})"
    if column.kind == "double" and c.java_type == "Float":
        bind = f"binder.double({name}, {py_str('java.lang.Float')})"
    condition = c.list_operation_condition
    # 多选字段按元素查询：整数与布尔照常转换，其余按字符串（JSON 数组文本里的字符串元素）
    if condition == "LIKE" or (c.is_collection and column.kind not in ("int", "short", "byte", "long", "bool")):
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


def base_resp_type(base_name: str, kind: str = "bool") -> str:
    """BaseDO 与租户字段在 RespVO 里的类型（按标准列名）。deleted 照 Java RespVO 的字段类型：MySQL bit(1) 导入为
    Boolean，响应 true/false；PostgreSQL int2 导入为 Short，Java 的 BeanUtils（Hutool 5.8.48 BeanUtil.toBean）把 DO 的
    Boolean 转成 0/1。"""
    if base_name in ("create_time", "update_time"):
        return "datetime | None"
    if base_name == "tenant_id":
        return "int"
    if base_name == "deleted":
        return "int" if kind in ("int", "short", "byte", "long") else "bool"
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
    # 表里有的 BaseDO 与租户列的标准名（按 BASE_COLUMNS 的顺序）
    base_columns: list[str] = field(default_factory=list)
    # 标准名 → 物理列名（MySQL 上大小写可能不同）
    base_physical: dict[str, str] = field(default_factory=dict)
    # 包路径各段在磁盘上的目录名（与 package 一致）
    module_dir: str = ""
    business_dir: str = ""
    # 主子表的主表：各子表（按子表编号升序，生成在主表的包里），主表模板是否为 MASTER_NORMAL、MASTER_INNER（新增、修改
    # 带上子表）或 MASTER_ERP（子表单独分页与增删改）
    subs: list[PyContext] = field(default_factory=list)
    master_merges: bool = False
    master_erp: bool = False
    # 主子表的子表（主表、单表上为默认值）：表名、表注释、models 里的表变量、接口路径（主表路径加子表的 strike case）、
    # 是否一对多、关联字段在表映射里的 key 与请求参数名（Java 属性名）、主表 SaveReqVO 里的属性名与 JSON 名、一对一
    # 时 ERP 新增的「已存在」错误码
    table_name: str = ""
    comment: str = ""
    table_var: str = "table"
    url: str = ""
    segment: str = ""
    many: bool = False
    join_key: str = ""
    join_param: str = ""
    join_strike: str = ""
    join_comment: str = ""
    field_name: str = ""
    field_attr: str = ""
    field_alias: str | None = None
    error_exists: str = ""
    # 仅树表生成以下错误码，名称保留 Java errorcode.vm 的拼写。
    tree_errors: dict[str, str] = field(default_factory=dict)

    @property
    def query_vo(self) -> str:
        return self.klass + ("ListReqVO" if self.tree_errors else "PageReqVO")

    @property
    def merges(self) -> bool:
        """主表的新增、修改一并写子表（MASTER_NORMAL、MASTER_INNER 且有子表）。"""
        return self.master_merges and bool(self.subs)

    @property
    def erp(self) -> bool:
        """子表单独分页与增删改（MASTER_ERP 且有子表）。"""
        return self.master_erp and bool(self.subs)

    @property
    def contexts(self) -> list[PyContext]:
        """本表与各子表：同一个包里的文件按它们合并导入。"""
        return [self, *self.subs]

    @property
    def has_tenant(self) -> bool:
        return "tenant_id" in self.base_columns

    @property
    def has_deleted(self) -> bool:
        return "deleted" in self.base_columns

    def base_column(self, name: str) -> str:
        """表映射里固定列的 `Column(...)` 参数：物理列名与标准名不同时以标准名作 key，租户条件、逻辑删除与审计写入
        照常用 `table.c.tenant_id` 等，SQL 与结果行用物理列名。"""
        physical = self.base_physical.get(name, name)
        key = "" if physical == name else f", key={py_str(name)}"
        return f"{py_str(physical)}, {BASE_COLUMN_TYPES[name]}{key}"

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
            base = base_resp_type(column.base_name, column.kind)
            return base if column.alias is None else f"Annotated[{base}, Field(alias={py_str(column.alias)})]"
        return column.resp_annotation

    def resp_value(self, c: GenColumn) -> str:
        column = self.col(c)
        if column.primary:
            return f"row[{py_str(self.pk_column)}]"
        if column.base:
            # 结果行的键是物理列名；deleted 列读出布尔，Short 字段转成 0/1
            value = f"row[{py_str(c.column_name)}]"
            short_deleted = column.base_name == "deleted" and base_resp_type("deleted", column.kind) == "int"
            return f"int({value})" if short_deleted else value
        return column.from_row

    def uses(self, columns: Iterable[GenColumn], text: str, attr: str = "condition") -> bool:
        return any(text in getattr(self.col(c), attr) for c in columns)

    @property
    def has_collection(self) -> bool:
        """本表或子表有多选字段（models 里生成 encode_list、decode_list）。"""
        return any(c.is_collection for py in self.contexts for c in py.model_columns)

    # ---------- 各文件的导入 ----------

    @property
    def models_imports(self) -> str:
        column_types = [py.col(c).model_type for py in self.contexts for c in py.model_columns]
        column_types += [BASE_COLUMN_TYPES[name] for py in self.contexts for name in py.base_columns]
        types = {text.partition("(")[0] for text in column_types}
        stdlib: dict[str, set[str]] = {}
        first: dict[str, set[str]] = {}
        db = types & {"Bit", "Deleted", "JavaDouble", "JavaFloat", "LocalDateTime"}
        if db:
            first["app.framework.db"] = db
        if self.has_collection:
            stdlib |= {"json": set(), "typing": {"Any"}}
        sqlalchemy = {"BigInteger", "Column", "MetaData", "Table"}
        sqlalchemy |= types & {"Date", "Integer", "Numeric", "SmallInteger", "String", "Text", "Time"}
        return import_section(stdlib, {"sqlalchemy": sqlalchemy}, first)

    @property
    def schemas_imports(self) -> str:
        save = [py.col(c).req_annotation for py in self.contexts for c in py.save_columns]
        resp = [py.resp_type(c) for py in self.contexts for c in py.resp_columns]
        query = [self.col(c).query_type for c in self.page_columns]
        texts = save + resp + query
        stdlib: dict[str, set[str]] = {"dataclasses": {"dataclass"}, "typing": {"Annotated"}}
        temporal = {name for name in ("date", "datetime", "time") if any(re.search(rf"\b{name}\b", t) for t in texts)}
        if temporal:
            stdlib["datetime"] = temporal
        if any("Decimal" in text for text in texts):
            stdlib["decimal"] = {"Decimal"}
        third: dict[str, set[str]] = {"sqlalchemy": {"RowMapping"}}
        aliases = [py.pk_alias for py in self.contexts]
        if self.merges:
            aliases += [sub.field_alias for sub in self.subs]
        if any(alias is not None for alias in aliases) or any("Field(" in text for text in save + resp):
            third["pydantic"] = {"Field"}
        markers = {"Int64"} | {
            name
            for name in (
                "DateTime",
                "Int8",
                "Int16",
                "Int32",
                "Int64List",
                "JavaDecimal",
                "JavaDouble",
                "JavaFloat",
                "LocalDate",
                "LocalTime",
                "NullableStringList",
            )
            if any(name in text for text in save)
        }
        first: dict[str, set[str]] = {
            "app.framework.web.request": markers | {"ReqModel"},
            "app.framework.web.result": {"RespModel"},
        }
        if not self.tree_errors:
            first["app.framework.common.pojo"] = {"PageParam"}
        rules = {name for name in ("NotEmpty", "NotNull") if any(f"{name}(" in text for text in save)}
        if rules:
            first["app.framework.web.validation"] = rules
        ranges: set[str] = {name for name in ("ClockRange", "DateRange", "TimeRange") if name in query}
        if ranges:
            first["app.framework.web.params"] = ranges
        if self.merges:
            # 主表 SaveReqVO 里的子表字段（嵌套的 DO 或 DO 数组）由 router 逐层转换
            first["app.framework.web.body"] = {"FieldType"}
        if any("decode_list(" in py.resp_value(c) for py in self.contexts for c in py.resp_columns):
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
        if not all(py.has_deleted for py in self.contexts):
            sqlalchemy.add("delete")
        if helpers:
            sqlalchemy.add("true")
        if "json_array_contains_if_present" in helpers:
            sqlalchemy |= {"not_", "or_"}
        db = {"audit_values", "first_mapping", "insert_returning_id"}
        if not self.tree_errors:
            db.add("paginate")
        if self.tree_errors or not all(sub.many for sub in self.subs):
            db.add("one_mapping")
        db |= {"not_deleted"} if any(py.has_deleted for py in self.contexts) else set()
        db |= {
            name
            for name in ("eq_if_present", "like_if_present", "between_if_present")
            if self.uses(self.page_columns, name + "(")
        }
        first: dict[str, set[str]] = {
            "app.framework.db": db,
            "app.framework.tenant": {"TenantScope"},
            self.package + ".models": {py.table_var for py in self.contexts},
            self.package + ".schemas": {self.query_vo},
        }
        if not self.tree_errors:
            first["app.framework.common.pojo"] = {"PageResult", "PageParam"} if self.erp else {"PageResult"}
        return import_section(stdlib, {"sqlalchemy": sqlalchemy, "sqlalchemy.ext.asyncio": {"AsyncSession"}}, first)

    @property
    def service_imports(self) -> str:
        first: dict[str, set[str]] = {
            "app.framework.db": {"Database"},
            "app.framework.common.exception": {"ServiceException"},
            "app.framework.tenant": {"TenantScope"},
            self.package: {"repository"},
            self.package + ".error_code": {self.error_not_exists},
            self.package + ".schemas": {self.query_vo, self.klass + "SaveReqVO"},
        }
        if self.tree_errors:
            first[self.package + ".error_code"].update(self.tree_errors.values())
        else:
            first["app.framework.common.pojo"] = {"PageResult"}
        if self.merges or self.erp:
            first[self.package + ".schemas"] |= {sub.klass + "SaveReqVO" for sub in self.subs}
        if self.erp:
            first["app.framework.common.pojo"] |= {"PageParam"}
            first[self.package + ".error_code"] |= {sub.error_not_exists for sub in self.subs}
            first[self.package + ".error_code"] |= {sub.error_exists for sub in self.subs if not sub.many}
        if any(py.uses(py.save_columns, "encode_list(", "to_model") for py in self.contexts):
            first[self.package + ".models"] = {"encode_list"}
        stdlib: dict[str, set[str]] = {"typing": {"Any"}}
        if not self.tree_errors:
            stdlib["collections.abc"] = {"Sequence"}
        if self.merges:
            stdlib["datetime"] = {"datetime"}
        third: dict[str, set[str]] = {"sqlalchemy": {"RowMapping"}, "sqlalchemy.ext.asyncio": {"AsyncSession"}}
        return import_section(stdlib, third, first)

    def excel_cell(self, c: GenColumn) -> tuple[str, str]:
        """respVO.vm 的 ExcelProperty：按响应字段取值，多选无字典时写 JSON 数组。"""
        col = self.col(c)
        value = f"item.{col.attr}"
        if c.is_collection and not col.base and not col.primary:
            if c.dict_type:
                return "multi_dict_cell", f"await multi_dict_cell(lookup, {py_str(c.dict_type)}, {value})"
            return "text", f"text(encode_list({value}))"
        if c.dict_type:
            return "dict_cell", f"await dict_cell(lookup, {py_str(c.dict_type)}, {value})"
        if col.primary:
            method = "long"
        elif col.base:
            method = {
                "tenant_id": "long",
                "create_time": "date_time",
                "update_time": "date_time",
                "deleted": "integer" if base_resp_type("deleted", col.kind) == "int" else "boolean",
            }.get(col.base_name, "text")
        else:
            method = {
                "long": "long",
                "int": "integer",
                "short": "integer",
                "byte": "integer",
                "bool": "boolean",
                "decimal": "numeric",
                "double": "numeric",
                "time": "date_time",
                "date": "date_cell",
                "clock": "time_cell",
                "string": "text",
            }[col.kind]
        return method, f"{method}({value})"

    @property
    def excel_dicts(self) -> bool:
        return any(c.dict_type for c in self.resp_columns)

    @property
    def router_imports(self) -> str:
        access = {"require_permission" if self.admin_scene else "AUTHENTICATED"}
        first: dict[str, set[str]] = {
            "app.framework.apilog.routes": {"Route"},
            "app.framework.apilog.operate_type": {"OPERATE_EXPORT"},
            "app.framework.dict": {"DictApi", "Dicts"} if self.excel_dicts else {"DictApi"},
            "app.framework.excel": {"Sheet", "write"} | {self.excel_cell(c)[0] for c in self.resp_columns},
            "app.framework.security": access,
            "app.framework.web.params": {"QueryBinder", "required_long"},
            "app.framework.web.request": {"Params", "bind_json"},
            "app.framework.web.result": {"success"},
            "app.framework.web.routing": {"RouteGroup"},
            "app.framework.web.security": {"operator", "tenant_scope"},
            self.package + ".schemas": {self.query_vo, self.klass + "RespVO", self.klass + "SaveReqVO"},
            self.package + ".service": {self.klass + "Service"},
        }
        stdlib: dict[str, set[str]] = {}
        if not self.tree_errors:
            first["app.framework.common.pojo"] = {"PageResult"}
            first["app.framework.web.params"].add("required_long_list")
            first["app.framework.excel"].add("export_page")
        if any("encode_list(" in self.excel_cell(c)[1] for c in self.resp_columns):
            first[self.package + ".models"] = {"encode_list"}
        if self.merges:
            # 主表的请求体带子表：按 Jackson 流式读取，子表字段逐层转换后再校验（见 router 的 _bind_save）
            stdlib = {"datetime": {"tzinfo"}, "typing": {"Any"}}
            body = {"RawMember", "decode_nested_object", "iter_object"}
            if any(sub.many for sub in self.subs):
                body.add("array_elements")
            first["app.framework.web.body"] = body
            first["app.framework.web.request"] = {"Params", "field_types", "read_json_body"}
            first["app.framework.web.validation"] = {"validate"}
        if self.merges or self.erp:
            sub_vos = {sub.klass + name for sub in self.subs for name in ("RespVO", "SaveReqVO")}
            first[self.package + ".schemas"] |= sub_vos
        third = {"starlette.requests": {"Request"}, "starlette.responses": {"Response"}}
        return import_section(stdlib, third, first)


def _public_attr(java_field: str) -> tuple[str, bool]:
    """Java 属性名对应的公开属性名与是否为普通写法。先按解析器的写法归一化（NFKC，非法字符换成下划线），再去掉前导
    下划线：Pydantic 把 `_` 开头的名字当私有属性，不进 model_fields，不参与绑定与输出，写库为 NULL、响应缺字段。
    `_1` 去掉后以数字开头、`__` 去掉后为空，补 `field_` 前缀（`field_1`、`field`）。归一化后本来就合法且不以下划线
    开头的是普通写法；`$price`（归一化为 `_price`）与 `_1` 这类改写过的名字不算。"""
    natural = py_identifier(to_underline_case(java_field), reserved=_RESERVED)
    if not natural.startswith("_"):
        return natural, True
    text = natural.lstrip("_")
    if not text.isidentifier():
        text = _identifier_text("field_" + text) if text else "field"
    return py_identifier(text, reserved=_RESERVED), False


def _attrs(columns: list[GenColumn]) -> list[str]:
    """各字段不重复的公开 Python 属性名：Java 属性名的下划线写法（NFKC 归一化，同解析器）。归一化后以下划线开头的名字
    （`_1`、`$price`）去掉前导下划线，必要时补 `field_` 前缀（见 `_public_attr`），由显式 alias 对应 Java 属性名，物理
    列不变。普通写法的属性名按字段顺序先到先得，但不能等于别的字段的 Java 属性名（VO 的 populate_by_name 会按名字把
    别的字段的 JSON 值填进来：`userName` 的属性 user_name 与 javaField 为 `user_name` 的字段同时出现时，前者让出
    user_name）；重名或让出的字段与改写过的字段一起加下划线后缀，直到不与任何字段的普通写法、别的字段的 Java 属性名、
    `id` 和固定列名重复，JSON 名由 alias 保持原 Java 属性名。后缀只加在末尾，属性名不会以下划线开头。此前重名的普通
    字段被静默丢掉，重名的固定列与主键在同一个 VO 里重复出现、生成的 schemas.py 编译失败（预览按系统异常）；`_1`、
    `$price` 曾生成为私有属性，保存返回成功但列为 NULL、详情缺字段。"""
    named = [_public_attr(c.java_field) for c in columns]
    wanted = [attr for attr, _ in named]
    plain = [ordinary for _, ordinary in named]
    fields = [c.java_field for c in columns]

    def foreign(index: int, attr: str) -> bool:
        # 与别的字段的 JSON 名相同：VO 按名字也能填值（populate_by_name），按别名读的请求体与按属性名构造的
        # RespVO 会把那一项的值填进这个字段
        return any(attr == name for other, name in enumerate(fields) if other != index)

    attrs: list[str | None] = [None] * len(columns)
    claimed: set[str] = set()
    for index, attr in enumerate(wanted):
        if plain[index] and attr not in claimed and not foreign(index, attr):
            attrs[index] = attr
            claimed.add(attr)
    taken = {"id", *BASE_COLUMNS, *claimed}
    for index, attr in enumerate(wanted):
        if attrs[index] is None:
            while attr in taken or foreign(index, attr):
                attr += "_"
            taken.add(attr)
            attrs[index] = attr
    return [attr for attr in attrs if attr is not None]


def new_py_context(ctx: GenContext) -> PyContext:
    """单表、子表单独生成与主表的 Python 包信息；主子表的子表（ctx.master 不为空）生成在主表的包里：请求体按 Java 的
    SubDO 绑定（各字段都可写、不做参数校验），响应为 SubDO 的全部字段，没有分页查询条件。"""
    master = ctx.master.py if ctx.master is not None else None
    sub = master is not None
    klass = upper_first(ctx.simple_class_name)
    if not klass[:1].isupper():
        klass = "X" + klass
    if master is not None:
        module_dir, business_dir = master.module_dir, master.business_dir
    else:
        module_dir = py_package_segment(ctx.table["module_name"], "module")
        business_dir = py_package_segment(ctx.table["business_name"], ctx.simple_class_name_underline_case.lower())
    py = PyContext(
        package=f"app.{module_dir}.{business_dir}",
        module_dir=module_dir,
        business_dir=business_dir,
        klass=py_identifier(klass),
        method=py_identifier(ctx.simple_class_name_underline_case.lower()),
        error_not_exists=py_identifier(ctx.simple_class_name_underline_case.upper() + "_NOT_EXISTS"),
        admin_scene=ctx.table["scene"] != SCENE_APP if master is None else master.admin_scene,
    )
    if ctx.tree_name_column is not None:
        prefix = py.error_not_exists.removesuffix("_NOT_EXISTS")
        name = to_underline_case(ctx.tree_name_column.java_field).upper()
        py.tree_errors = {
            "children": prefix + "_EXITS_CHILDREN",
            "missing": prefix + "_PARENT_NOT_EXITS",
            "self": prefix + "_PARENT_ERROR",
            "duplicate": py_identifier(f"{prefix}_{name}_DUPLICATE"),
            "cycle": prefix + "_PARENT_IS_CHILD",
        }
    primary = ctx.primary_column
    for c, attr in zip(ctx.columns, _attrs(ctx.columns), strict=True):
        base_name = "" if c is primary else base_column_name(c, ctx.db_type)
        py.columns[id(c)] = new_py_column(c, attr, base_name, validate=not sub)
        if base_name:
            py.base_physical[base_name] = c.column_name
    py.base_columns = [name for name in BASE_COLUMNS if name in py.base_physical]
    if primary is not None:
        column = py.col(primary)
        column.primary = True
        py.pk_column = primary.column_name
        py.pk_attr = column.attr
        py.pk_alias = None if to_camel(py.pk_attr) == primary.java_field else primary.java_field
    for c in ctx.columns:
        column = py.col(c)
        if column.base or c is primary:
            if sub or c.list_operation_result:
                py.resp_columns.append(c)
            if not sub and c.list_operation:
                py.page_columns.append(c)
            continue
        if primary is None and (column.attr == "id" or c.column_name == "id"):
            continue  # 没有主键标记时表映射与 SaveReqVO 按 id 生成主键，同名的 id 列不再重复
        py.model_columns.append(c)
        if sub or c.create_operation or c.update_operation:
            py.save_columns.append(c)
        if sub or c.list_operation_result:
            py.resp_columns.append(c)
        if not sub and c.list_operation:
            py.page_columns.append(c)
    if sub:
        _init_sub(ctx, py)
    return py


def _init_sub(ctx: GenContext, py: PyContext) -> None:
    """子表的表变量、接口路径与关联字段：关联字段写库与查询用它在表映射里的 key（主键为主键列，BaseDO 字段为
    标准名）。"""
    join = ctx.join_column
    if join is None:  # GenContext 已校验
        raise ValueError(f"子表 {ctx.table['table_name']} 的关联字段不存在")
    py.table_name = ctx.table["table_name"]
    py.comment = ctx.table["class_comment"]
    py.table_var = py.method + "_table"
    py.url = ctx.base_url
    py.segment = "/" + ctx.simple_class_name_strike_case
    py.many = ctx.many
    py.join_key = py.pk_column if join is ctx.primary_column else (py.col(join).base_name or join.column_name)
    py.join_param = join.java_field
    py.join_strike = ctx.join_strike_case
    py.join_comment = join.column_comment
    py.field_name = ctx.field_name
    py.error_exists = py_identifier(ctx.simple_class_name_underline_case.upper() + "_EXISTS")


def _generated_names(py: PyContext, *, master: bool) -> list[str]:
    """一张表在同一个包里生成的模块级名字与 Service 方法名（主表、子表各自的命名规则，见 templates/python）。"""
    m = py.method
    if master:
        # router 里的接口函数与各模块的固定名字
        fixed = (
            "create update delete delete_list get page register API_ROUTES _TAG _PREFIX table metadata encode_list"
            " decode_list _not_null _validate_exists _bind_save select_by_id select_page insert_row update_by_id"
            " delete_by_ids _scope _audit _select _PK ne_if_present compare_if_present json_array_contains_if_present"
        ).split()
        own = [f"create_{m}", f"update_{m}", f"delete_{m}", f"get_{m}", f"delete_{m}_list", f"get_{m}_page"]
        return [*own, *fixed, py.error_not_exists]
    return [
        py.error_not_exists,
        py.error_exists,
        *(f"{name}_{m}" for name in ("create", "update", "delete", "get", "_create", "_update")),
        *(f"get_{m}_{name}" for name in ("page", "list_by_join", "by_join")),
        f"delete_{m}_list",
        f"_validate_{m}_exists",
        *(f"select_{m}_{name}" for name in ("by_id", "list_by_join", "by_join", "page")),
        f"insert_{m}_row",
        f"update_{m}_by_id",
        *(f"delete_{m}_{name}" for name in ("by_ids", "by_join_ids")),
        *(f"_{m}_{name}" for name in ("scope", "audit", "select", "pk", "join", "values")),
        f"_delete_{m}_where",
        f"_bind_{m}_sub",
        f"{m}_table",
    ]


def link_subs(py: PyContext, subs: list[PyContext], *, merges: bool, erp: bool) -> None:
    """把子表挂到主表上：子表在主表 SaveReqVO 里的属性名（Java 属性名为子表类名首字母小写，一对多加 s）按普通字段的
    规则取下划线写法，与主表的字段、主键和前面的子表重名时加下划线后缀，JSON 名由 alias 保持。子表类名或生成的函数名
    与主表、其它子表重名时报错（ValueError），不生成互相覆盖的代码。"""
    py.subs, py.master_merges, py.master_erp = subs, merges, erp
    taken = {py.pk_attr, *(py.col(c).attr for c in py.save_columns)}
    classes = {py.klass: py.table_name or "主表"}
    names = dict.fromkeys(_generated_names(py, master=True), "主表")
    for sub in subs:
        if sub.klass in classes:
            raise ValueError(
                f"子表 {sub.table_name} 的类名 {sub.klass} 与 {classes[sub.klass]} 重复，无法生成 Python 代码"
            )
        classes[sub.klass] = sub.table_name
        for name in _generated_names(sub, master=False):
            if name in names:
                raise ValueError(f"子表 {sub.table_name} 生成的名字 {name} 与 {names[name]} 重复，无法生成 Python 代码")
            names[name] = sub.table_name
        attr, _ = _public_attr(sub.field_name)
        while attr in taken:
            attr += "_"
        taken.add(attr)
        sub.field_attr = attr
        sub.field_alias = None if to_camel(attr) == sub.field_name else sub.field_name
