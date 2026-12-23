"""与业务表无关的数据库辅助（对应 Java yudao-spring-boot-starter-mybatis）：连接串、列类型、连接与命名锁、查询
入口和启动时的只读结构检查。字段加密见同包 encryptor。"""

from app.framework.db.database import (
    DEFAULT_MAX_OPEN_CONNS,
    MYSQL_LOCK_NAME_SQL,
    Database,
    NamedLockBusyError,
    TooManyResultsError,
    after_commit,
)
from app.framework.db.db_type import MYSQL, ORACLE, POSTGRESQL, SQLSERVER
from app.framework.db.query import (
    SEQUENCE_OVERRIDES,
    audit_values,
    auto_id,
    between_if_present,
    eq_if_present,
    find_in_set,
    first_mapping,
    insert_returning_id,
    like_if_present,
    mark_deleted,
    mark_deleted_by,
    not_deleted,
    one_mapping,
    paginate,
    sequence_name,
)
from app.framework.db.schema import SchemaCheckError, check_columns, columns
from app.framework.db.types import Bit, Deleted, JavaDouble, JavaFloat, LocalDateTime, NumericId
from app.framework.db.url import DatabaseUrl, DatabaseUrlError, parse_database_url, parse_mysql_url

__all__ = [
    "DEFAULT_MAX_OPEN_CONNS",
    "MYSQL",
    "MYSQL_LOCK_NAME_SQL",
    "ORACLE",
    "POSTGRESQL",
    "SEQUENCE_OVERRIDES",
    "SQLSERVER",
    "Bit",
    "Database",
    "DatabaseUrl",
    "DatabaseUrlError",
    "Deleted",
    "JavaDouble",
    "JavaFloat",
    "LocalDateTime",
    "NamedLockBusyError",
    "NumericId",
    "SchemaCheckError",
    "TooManyResultsError",
    "after_commit",
    "audit_values",
    "auto_id",
    "between_if_present",
    "check_columns",
    "columns",
    "eq_if_present",
    "find_in_set",
    "first_mapping",
    "insert_returning_id",
    "like_if_present",
    "mark_deleted",
    "mark_deleted_by",
    "not_deleted",
    "one_mapping",
    "paginate",
    "parse_database_url",
    "parse_mysql_url",
    "sequence_name",
]
