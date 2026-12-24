"""读取数据库表结构，对应 Java DatabaseTableServiceImpl（MyBatis Plus Generator 3.5.18.1 基于 JDBC DatabaseMetaData），
规则同 Go 参照 `internal/infra/codegen/meta.go`。

MySQL 经 information_schema 读取当前库（DATABASE()）的普通表，JDBC 类型名与 Connector/J（useInformationSchema=true、
tinyInt1isBit=true、yearIsDateType=true）报告的一致，Java 类型按 Generator 的 TypeRegistry（DateType.TIME_PACK）换算。
PostgreSQL 经 pg_catalog 读取当前 schema（current_schema()）的普通表与分区表，JDBC 类型名与 pgjdbc 42.7.14 getColumns
报告的一致。对照样本是 Java 读取同一批表的实测（e2e/python/fixtures/codegen_*_meta.json）。
Oracle 经 all_objects、all_tab_cols 读取当前 schema 的普通表，取数条件与 JDBC 类型照 ojdbc 23.7 驱动里的 SQL。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from app.framework.db import MYSQL, ORACLE, POSTGRESQL
from app.infra.codegen.meta.naming import equals_ignore_case, underline_to_camel

# 列表时排除的表名（Java StrategyConfig.addExclude）：工作流、定时任务、Oracle 系统表与带 `$` 的表
EXCLUDE_TABLES = (
    r"ACT_[\S\s]+|QRTZ_[\S\s]+|FLW_[\S\s]+|act_[\S\s]+|qrtz_[\S\s]+|flw_[\S\s]+",
    r"IMPDP_[\S\s]+|ALL_[\S\s]+|HS_[\S\s]+|impdp_[\S\s]+|all_[\S\s]+|hs_[\S\s]+",
    r"[\S\s]+\$[\S\s]+|[\S\s]+\$",
)


@dataclass(frozen=True, slots=True)
class DbTable:
    name: str
    comment: str


@dataclass(frozen=True, slots=True)
class DbField:
    """Generator TableField 里代码生成用到的部分。"""

    name: str
    jdbc_type: str  # JdbcType#name()，如 BIGINT、VARCHAR
    java_type: str  # DbColumnType#getType()，如 Long、String
    property_name: str
    nullable: bool
    key_flag: bool
    comment: str


@dataclass(frozen=True, slots=True)
class DbTableInfo:
    """Generator TableInfo。"""

    name: str
    comment: str
    have_primary_key: bool
    fields: tuple[DbField, ...]


def format_comment(comment: str | None) -> str:
    """DatabaseMetaDataWrapper#formatComment：空白注释为空串，`\\r\\n` 换成制表符。"""
    if comment is None or not comment.strip():
        return ""
    return comment.replace("\r\n", "\t")


def table_name_matches(pattern: str, table: str) -> bool:
    """StrategyConfig#tableNameMatches：忽略大小写相等，或把配置的名字当 Java 正则全匹配（无法编译时不匹配）。只用于
    固定的排除规则 EXCLUDE_TABLES；用户提交的表名按 include_names、include_matches 只做字面比较。"""
    if equals_ignore_case(pattern, table):
        return True
    try:
        return re.fullmatch(pattern, table) is not None
    except re.error:
        return False


def include_names(name: str) -> list[str]:
    """导入、同步时的表名 → StrategyConfig.Builder#addInclude(String)（MyBatis-Plus 3.5.18.1）：按逗号拆开，同 Java
    `String#split(",")`（去掉末尾的空串，不去空白）；只有逗号时为空列表。"""
    parts = name.split(",")
    while parts and parts[-1] == "":
        parts.pop()
    return [part for part in parts if part != ""]


def include_matches(names: Sequence[str], table: str) -> bool:
    """拆开后的任一名字与表名忽略大小写相等（Java tableNameMatches 的 String#equalsIgnoreCase 分支，逐字符按 Java 17
    Character 映射比较：PROBE_İ 与 probe_i、probe_ı 与 PROBE_I 都相等，ß 与 SS 不等）。不把用户提交的名字当正则（有意
    差异：Java 还按正则全匹配，回溯开销高的模式会阻塞本进程的事件循环），匹配成本与表数、名字数成正比。"""
    return any(equals_ignore_case(name, table) for name in names)


def mysql_jdbc_type(data_type: str, column_type: str) -> str:
    """MySQL 列的 JDBC 类型名（Connector/J MysqlType 对应的 java.sql.Types）。"""
    if data_type == "tinyint":
        return "BIT" if column_type.startswith("tinyint(1)") else "TINYINT"
    return _MYSQL_TYPES.get(data_type, "OTHER")


_MYSQL_TYPES = {
    "bit": "BIT",
    "smallint": "SMALLINT",
    "mediumint": "INTEGER",
    "int": "INTEGER",
    "integer": "INTEGER",
    "bigint": "BIGINT",
    "float": "REAL",
    "double": "DOUBLE",
    "real": "DOUBLE",
    "decimal": "DECIMAL",
    "numeric": "DECIMAL",
    "date": "DATE",
    "year": "DATE",
    "datetime": "TIMESTAMP",
    "timestamp": "TIMESTAMP",
    "time": "TIME",
    "char": "CHAR",
    "enum": "CHAR",
    "set": "CHAR",
    "varchar": "VARCHAR",
    "tinytext": "VARCHAR",
    "text": "LONGVARCHAR",
    "mediumtext": "LONGVARCHAR",
    "longtext": "LONGVARCHAR",
    "json": "LONGVARCHAR",
    "binary": "BINARY",
    "varbinary": "VARBINARY",
    "tinyblob": "VARBINARY",
    "blob": "LONGVARBINARY",
    "mediumblob": "LONGVARBINARY",
    "longblob": "LONGVARBINARY",
    **dict.fromkeys(
        (
            "geometry",
            "point",
            "linestring",
            "polygon",
            "multipoint",
            "multilinestring",
            "multipolygon",
            "geometrycollection",
            "geomcollection",
        ),
        "BINARY",
    ),
}

_JAVA_TYPES = {
    "BOOLEAN": "Boolean",
    "TINYINT": "Byte",
    "SMALLINT": "Short",
    "INTEGER": "Integer",
    "BIGINT": "Long",
    "FLOAT": "Double",
    "REAL": "Double",
    "DOUBLE": "Double",
    "DATE": "LocalDate",
    "TIME": "LocalTime",
    "TIMESTAMP": "LocalDateTime",
    **dict.fromkeys(("CHAR", "VARCHAR", "LONGVARCHAR", "NCHAR", "NVARCHAR", "LONGNVARCHAR", "CLOB", "NCLOB"), "String"),
    **dict.fromkeys(("BINARY", "VARBINARY", "LONGVARBINARY", "BLOB"), "byte[]"),
}


def java_type_of(jdbc_type: str, length: int, scale: int) -> str:
    """Generator TypeRegistry#getColumnType（DateType.TIME_PACK）。"""
    if jdbc_type == "BIT":
        return "byte[]" if length > 1 else "Boolean"
    if jdbc_type in ("DECIMAL", "NUMERIC"):
        if scale > 0 or length > 18:
            return "BigDecimal"
        if length > 9:
            return "Long"
        return "Integer" if length > 4 else "Short"
    return _JAVA_TYPES.get(jdbc_type, "Object")


_PG_TYPES = {
    "int2": "SMALLINT",
    "int4": "INTEGER",
    "int8": "BIGINT",
    "oid": "BIGINT",
    "money": "DOUBLE",
    "float8": "DOUBLE",
    "numeric": "NUMERIC",
    "float4": "REAL",
    "char": "CHAR",
    "bpchar": "CHAR",
    "varchar": "VARCHAR",
    "text": "VARCHAR",
    "name": "VARCHAR",
    "bytea": "BINARY",
    "bool": "BIT",
    "bit": "BIT",
    "date": "DATE",
    "time": "TIME",
    "timetz": "TIME",
    "timestamp": "TIMESTAMP",
    "timestamptz": "TIMESTAMP",
    "xml": "SQLXML",
}


def postgres_jdbc_type(type_name: str, typtype: str, category: str) -> str:
    """PostgreSQL 列的 JDBC 类型名（pgjdbc getColumns 的 DATA_TYPE）：域、复合、枚举按 typtype 判断，数组按
    typcategory，其余按内置类型名（TypeInfoCache），未知类型为 OTHER。"""
    by_typtype = {"c": "STRUCT", "d": "DISTINCT", "e": "VARCHAR"}.get(typtype)
    if by_typtype is not None:
        return by_typtype
    if category == "A":
        return "ARRAY"
    return _PG_TYPES.get(type_name, "OTHER")


def postgres_length(type_name: str, typmod: int) -> tuple[int, int]:
    """pgjdbc 报告的 COLUMN_SIZE、DECIMAL_DIGITS 中代码生成用到的部分：bool 长度 1，bit(n) 长度 n，numeric(p,s) 为
    (p, s)，不带精度的 numeric 为 (0, 0)。其它类型的长度不影响 Java 类型，记为 0。"""
    if type_name == "bool":
        return 1, 0
    if type_name == "bit":
        return max(typmod, 0), 0
    if type_name == "numeric" and typmod >= 4:
        typmod -= 4
        return (typmod >> 16) & 0xFFFF, typmod & 0xFFFF
    return 0, 0


_ORACLE_TYPES = {
    "BLOB": "BLOB",
    "BOOLEAN": "BOOLEAN",
    "CHAR": "CHAR",
    "CLOB": "CLOB",
    "DATE": "TIMESTAMP",  # 驱动默认 mapDateToTimestamp=true
    "FLOAT": "FLOAT",
    "LONG": "LONGVARCHAR",
    "LONG RAW": "LONGVARBINARY",
    "NCHAR": "NCHAR",
    "NCLOB": "NCLOB",
    "NUMBER": "NUMERIC",
    "NVARCHAR2": "NVARCHAR",
    "RAW": "VARBINARY",
    "ROWID": "ROWID",
    "UROWID": "ROWID",
    "VARCHAR2": "VARCHAR",
    "XMLTYPE": "SQLXML",
}


def oracle_jdbc_type(data_type: str, typecode: str | None = None) -> str:
    """Oracle 列的 JDBC 类型名（ojdbc 23.7 getColumns 的 DATA_TYPE）。BINARY_FLOAT、BINARY_DOUBLE、带时区的时间与
    INTERVAL 是驱动私有的类型码，Generator 归为 OTHER；typecode 是自定义类型在 all_types 里的种类。"""
    if data_type.startswith("TIMESTAMP"):
        return "OTHER" if data_type.endswith("TIME ZONE") else "TIMESTAMP"
    known = _ORACLE_TYPES.get(data_type)
    if known is not None:
        return known
    return {"OBJECT": "STRUCT", "COLLECTION": "ARRAY"}.get(typecode or "", "OTHER")


def oracle_length(precision: int | None, scale: int | None) -> tuple[int, int]:
    """ojdbc 报告的 NUMBER 的 COLUMN_SIZE、DECIMAL_DIGITS：没有精度也没有小数位的 `NUMBER` 是 (0, -127)（驱动默认
    J2EE13Compliant=false），所以 Java 类型是 Short；只没有精度的（`INTEGER`、`NUMBER(*,0)`）长度为 38。"""
    if precision is None:
        return (0, -127) if scale is None else (38, scale)
    return precision, scale or 0


def java_sort_key(name: str) -> tuple[int, ...]:
    """Java String#compareTo：按 UTF-16 码元比较。"""
    units: list[int] = []
    for ch in name:
        code = ord(ch)
        if code >= 0x10000:
            code -= 0x10000
            units.extend((0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)))
        else:
            units.append(code)
    return tuple(units)


def sort_by_name(tables: Sequence[DbTable]) -> list[DbTable]:
    """Comparator.comparing(TableInfo::getName)，稳定排序。"""
    return sorted(tables, key=lambda table: java_sort_key(table.name))


def select_tables(tables: Sequence[DbTable], name: str | None) -> list[DbTable]:
    """DatabaseTableServiceImpl#getTableList0 的过滤与排序：没有表名（null、空串）时排除系统表；有表名时取与任一名字匹配
    的表；只有逗号时 include、exclude 都为空，Generator 不过滤，系统表也在内。"""
    if not name:
        kept = [t for t in tables if not any(table_name_matches(p, t.name) for p in EXCLUDE_TABLES)]
    elif names := include_names(name):
        kept = [t for t in tables if include_matches(names, t.name)]
    else:
        kept = list(tables)
    return sort_by_name(kept)


# 执行一条只读查询，返回各行（元组）。参数按方言的占位符：MySQL `%s`、PostgreSQL `$1`、Oracle `:1`
Fetch = Callable[[str, Sequence[Any]], Awaitable[list[tuple[Any, ...]]]]

_MYSQL_TABLES = (
    "SELECT CAST(TABLE_NAME AS CHAR), CAST(TABLE_COMMENT AS CHAR) "
    "FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'"
)
_POSTGRES_TABLES = (
    "SELECT c.relname::text, obj_description(c.oid, 'pg_class') "
    "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p')"
)
_MYSQL_KEYS = (
    "SELECT CAST(COLUMN_NAME AS CHAR) FROM information_schema.KEY_COLUMN_USAGE "
    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND CONSTRAINT_NAME = 'PRIMARY'"
)
_MYSQL_COLUMNS = (
    "SELECT CAST(COLUMN_NAME AS CHAR), CAST(DATA_TYPE AS CHAR), CAST(COLUMN_TYPE AS CHAR), "
    "CAST(IS_NULLABLE AS CHAR), CAST(COLUMN_COMMENT AS CHAR), CAST(NUMERIC_PRECISION AS SIGNED), "
    "CAST(NUMERIC_SCALE AS SIGNED) "
    "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION"
)
# 非空包括域上的 NOT NULL（同 pgjdbc）；跳过已删除的列。主键列按主键约束的 conkey（同 pgjdbc 42.7.14
# getPrimaryKeys）：主键索引的 indkey 末尾还有 INCLUDE 附带列，它们不是主键
_POSTGRES_COLUMNS = (
    "SELECT a.attname::text, t.typname::text, t.typtype::text, t.typcategory::text, a.atttypmod, "
    "(a.attnotnull OR (t.typtype = 'd' AND t.typnotnull)), col_description(c.oid, a.attnum), "
    "EXISTS (SELECT 1 FROM pg_catalog.pg_constraint con WHERE con.conrelid = c.oid AND con.contype = 'p' "
    "AND a.attnum = ANY (con.conkey)) "
    "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    "JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid JOIN pg_catalog.pg_type t ON t.oid = a.atttypid "
    "WHERE n.nspname = current_schema() AND c.relname = $1 AND a.attnum > 0 AND NOT a.attisdropped "
    "ORDER BY a.attnum"
)
# 同 ojdbc getTables、getColumns、getPrimaryKeys：只取 TABLE，列取用户定义的（含不可见列，不含系统生成的隐藏列）
_ORACLE_TABLES = (
    "SELECT o.object_name, c.comments FROM all_objects o "
    "LEFT JOIN all_tab_comments c ON c.owner = o.owner AND c.table_name = o.object_name "
    "WHERE o.owner = SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA') AND o.object_type = 'TABLE'"
)
_ORACLE_COLUMNS = (
    "SELECT t.column_name, t.data_type, t.data_precision, t.data_scale, t.nullable, c.comments, "
    "(SELECT MAX(a.typecode) FROM all_types a WHERE a.owner = t.data_type_owner AND a.type_name = t.data_type), "
    "CASE WHEN EXISTS (SELECT 1 FROM all_constraints k JOIN all_cons_columns p "
    "ON p.owner = k.owner AND p.constraint_name = k.constraint_name AND p.table_name = k.table_name "
    "WHERE k.owner = t.owner AND k.table_name = t.table_name AND k.constraint_type = 'P' "
    "AND p.column_name = t.column_name) THEN 1 ELSE 0 END "
    "FROM all_tab_cols t LEFT JOIN all_col_comments c "
    "ON c.owner = t.owner AND c.table_name = t.table_name AND c.column_name = t.column_name "
    "WHERE t.owner = SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA') AND t.table_name = :1 AND t.user_generated = 'YES' "
    "ORDER BY t.column_id"
)


class MetaReader:
    """一个数据源连接上的表结构读取。"""

    def __init__(self, kind: str, fetch: Fetch) -> None:
        if kind not in (MYSQL, POSTGRESQL, ORACLE):
            raise RuntimeError(f"代码生成只支持读取 MySQL、PostgreSQL、Oracle 数据源的表结构（当前为 {kind}）")
        self.kind = kind
        self._fetch = fetch

    async def all_tables(self) -> list[DbTable]:
        """当前库的全部普通表，不排除任何表。"""
        sql = {MYSQL: _MYSQL_TABLES, POSTGRESQL: _POSTGRES_TABLES, ORACLE: _ORACLE_TABLES}[self.kind]
        return [DbTable(str(row[0]), format_comment(row[1])) for row in await self._fetch(sql, ())]

    async def list_tables(self) -> list[DbTable]:
        """DatabaseTableServiceImpl#getTableList0(id, null)：排除系统表后按表名排序（不读取字段）。"""
        return select_tables(await self.all_tables(), None)

    async def get_table(self, name: str | None) -> DbTableInfo | None:
        """DatabaseTableServiceImpl#getTable：按表名过滤（select_tables）后取排序的第一张，没有时为 None。"""
        tables = select_tables(await self.all_tables(), name)
        if not tables:
            return None
        table = tables[0]
        read = {MYSQL: self._mysql_fields, POSTGRESQL: self._postgres_fields, ORACLE: self._oracle_fields}[self.kind]
        columns = await read(table.name)
        # Generator 以小写列名为键收集字段，忽略大小写重名时后一列覆盖前一列（位置不变）
        fields: list[DbField] = []
        positions: dict[str, int] = {}
        for field in columns:
            key = field.name.lower()
            if key in positions:
                fields[positions[key]] = field
            else:
                positions[key] = len(fields)
                fields.append(field)
        return DbTableInfo(table.name, table.comment, any(field.key_flag for field in fields), tuple(fields))

    async def _mysql_fields(self, table: str) -> list[DbField]:
        keys = {str(row[0]) for row in await self._fetch(_MYSQL_KEYS, (table,))}
        fields = []
        for name, data_type, column_type, nullable, comment, precision, scale in await self._fetch(
            _MYSQL_COLUMNS, (table,)
        ):
            data_type, column_type = str(data_type).lower(), str(column_type).lower()
            jdbc_type = mysql_jdbc_type(data_type, column_type)
            length = int(precision or 0)
            if jdbc_type == "BIT" and data_type == "tinyint":
                length = 1
            fields.append(
                DbField(
                    name=str(name),
                    jdbc_type=jdbc_type,
                    java_type=java_type_of(jdbc_type, length, int(scale or 0)),
                    property_name=underline_to_camel(str(name)),
                    nullable=nullable == "YES",
                    key_flag=name in keys,
                    comment=format_comment(comment),
                )
            )
        return fields

    async def _postgres_fields(self, table: str) -> list[DbField]:
        fields = []
        for name, type_name, typtype, category, typmod, not_null, comment, key_flag in await self._fetch(
            _POSTGRES_COLUMNS, (table,)
        ):
            jdbc_type = postgres_jdbc_type(type_name, typtype, category)
            length, scale = postgres_length(type_name, int(typmod))
            fields.append(
                DbField(
                    name=str(name),
                    jdbc_type=jdbc_type,
                    java_type=java_type_of(jdbc_type, length, scale),
                    property_name=underline_to_camel(str(name)),
                    nullable=not not_null,
                    key_flag=bool(key_flag),
                    comment=format_comment(comment),
                )
            )
        return fields

    async def _oracle_fields(self, table: str) -> list[DbField]:
        fields = []
        for name, data_type, precision, scale, nullable, comment, typecode, key_flag in await self._fetch(
            _ORACLE_COLUMNS, (table,)
        ):
            jdbc_type = oracle_jdbc_type(str(data_type), typecode)
            fields.append(
                DbField(
                    name=str(name),
                    jdbc_type=jdbc_type,
                    java_type=java_type_of(jdbc_type, *oracle_length(precision, scale)),
                    property_name=underline_to_camel(str(name)),
                    nullable=nullable == "Y",
                    key_flag=bool(key_flag),
                    comment=format_comment(comment),
                )
            )
        return fields


def db_type_of_url(url: str) -> str:
    """yudao JdbcUtils#getDbType（MyBatis Plus 3.5.18 的识别顺序；HighGo、openGauss、GaussDB 归为 PostgreSQL），结果
    是 DbType 枚举名。"""
    url = url.strip().lower()
    db_type = "OTHER"
    for needles, name in _DB_TYPES:
        if any(
            (re.search(needle[1:], url) is not None) if needle.startswith("~") else needle in url for needle in needles
        ):
            db_type = name
            break
    if db_type == "SQL_SERVER" and ":jtds" in url:
        db_type = "SQL_SERVER2005"
    return "POSTGRE_SQL" if db_type in ("HIGH_GO", "OPENGAUSS", "GAUSS_DB") else db_type


# 按顺序匹配；`~` 开头的是正则
_DB_TYPES: tuple[tuple[tuple[str, ...], str], ...] = (
    ((":mysql:", ":cobar:"), "MYSQL"),
    ((":mariadb:",), "MARIADB"),
    ((":oracle:",), "ORACLE"),
    ((":polardb:", ":polardb2:"), "POLARDB"),
    ((":sqlserver:", ":microsoft:"), "SQL_SERVER"),
    ((":postgresql:",), "POSTGRE_SQL"),
    ((":hsqldb:",), "HSQL"),
    ((":db2:",), "DB2"),
    ((":sqlite:",), "SQLITE"),
    ((":h2:",), "H2"),
    ((":lealone:",), "LEALONE"),
    ((r"~:dm\d*:",), "DM"),
    ((":xugu:",), "XU_GU"),
    ((r"~:kingbase\d*:",), "KINGBASE_ES"),
    ((":phoenix:",), "PHOENIX"),
    ((":zenith:",), "GAUSS"),
    ((":gaussdb:",), "GAUSS_DB"),
    ((":gbase:",), "GBASE"),
    ((":gbasedbt-sqli:", ":informix-sqli:"), "GBASE_8S"),
    ((":gbase8s-pg:",), "GBASE8S_PG"),
    ((":gbase8c:",), "GBASE_8C"),
    ((":ch:", ":clickhouse:"), "CLICK_HOUSE"),
    ((":oscar:",), "OSCAR"),
    ((":sybase:",), "SYBASE"),
    ((":oceanbase:",), "OCEAN_BASE"),
    ((":highgo:",), "HIGH_GO"),
    ((":cubrid:",), "CUBRID"),
    ((":sundb:",), "SUNDB"),
    ((":sap:",), "SAP_HANA"),
    ((":impala:",), "IMPALA"),
    ((":vertica:",), "VERTICA"),
    ((":xcloud:",), "XCloud"),
    ((":firebirdsql:",), "FIREBIRD"),
    ((":redshift:",), "REDSHIFT"),
    ((":opengauss:",), "OPENGAUSS"),
    ((":taos:", ":taos-rs:", ":taos-ws:"), "TDENGINE"),
    ((":informix",), "INFORMIX"),
    ((":sinodb",), "SINODB"),
    ((":uxdb:",), "UXDB"),
    ((":trino:",), "TRINO"),
    ((":presto:",), "PRESTO"),
    ((":derby:",), "DERBY"),
    ((":vastbase:",), "VASTBASE"),
    ((":goldendb:",), "GOLDENDB"),
    ((":duckdb:",), "DUCKDB"),
    ((":yasdb:",), "YASDB"),
    ((":hive2:", ":inceptor2:"), "HIVE2"),
)
