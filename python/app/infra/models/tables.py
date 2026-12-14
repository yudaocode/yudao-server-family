"""infra 模块的表映射（SQLAlchemy Core，只列用到的列）。表结构以仓库根 sql/ 为准，应用不建表、不改表。

忽略租户的表：infra_config（ConfigDO 标注 @TenantIgnore，参数配置全局共享，没有 tenant_id 列），
infra_file_config、infra_file、infra_file_content（文件配置与文件，所有租户共用），infra_data_source_config（数据源配置）。
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, Integer, LargeBinary, MetaData, SmallInteger, String, Table, Text

from app.framework.db import Bit, Deleted, LocalDateTime

metadata = MetaData()


def _audit() -> list[Column[object]]:
    return [
        Column("creator", String(64)),
        Column("create_time", LocalDateTime()),
        Column("updater", String(64)),
        Column("update_time", LocalDateTime()),
        Column("deleted", Deleted()),
    ]


config = Table(
    "infra_config",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("category", String(50)),
    Column("type", SmallInteger),
    Column("name", String(100)),
    Column("config_key", String(100)),
    Column("value", String(500)),
    Column("visible", Bit()),
    Column("remark", String(500)),
    *_audit(),
)


def _request_columns() -> list[Column[object]]:
    return [
        Column("trace_id", String(64)),
        Column("user_id", BigInteger),
        Column("user_type", SmallInteger),
        Column("application_name", String(50)),
        Column("request_method", String(16)),
        Column("request_url", String(255)),
    ]


# ApiAccessLogDO、ApiErrorLogDO 继承 BaseDO、没有 @TenantIgnore：读写都按租户
api_access_log = Table(
    "infra_api_access_log",
    metadata,
    Column("id", BigInteger, primary_key=True),
    *_request_columns(),
    Column("request_params", Text),
    Column("response_body", Text),
    Column("user_ip", String(50)),
    Column("user_agent", String(512)),
    Column("operate_module", String(50)),
    Column("operate_name", String(50)),
    Column("operate_type", SmallInteger),
    Column("begin_time", LocalDateTime()),
    Column("end_time", LocalDateTime()),
    Column("duration", Integer),
    Column("result_code", Integer),
    Column("result_msg", String(512)),
    *_audit(),
    Column("tenant_id", BigInteger),
)

api_error_log = Table(
    "infra_api_error_log",
    metadata,
    Column("id", BigInteger, primary_key=True),
    *_request_columns(),
    Column("request_params", String(8000)),
    Column("user_ip", String(50)),
    Column("user_agent", String(512)),
    Column("exception_time", LocalDateTime()),
    Column("exception_name", String(128)),
    Column("exception_message", Text),
    Column("exception_root_cause_message", Text),
    Column("exception_stack_trace", Text),
    Column("exception_class_name", String(512)),
    Column("exception_file_name", String(512)),
    Column("exception_method_name", String(512)),
    Column("exception_line_number", Integer),
    Column("process_status", SmallInteger),
    Column("process_time", LocalDateTime()),
    Column("process_user_id", Integer),
    *_audit(),
    Column("tenant_id", BigInteger),
)

# FileConfigDO、FileDO、FileContentDO 标注 @TenantIgnore：没有 tenant_id 列，所有租户共用
file_config = Table(
    "infra_file_config",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(63)),
    Column("storage", SmallInteger),
    Column("remark", String(255)),
    Column("master", Bit()),
    Column("config", String(4096)),
    *_audit(),
)

file = Table(
    "infra_file",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("config_id", BigInteger),
    Column("name", String(256)),
    Column("path", String(512)),
    Column("url", String(1024)),
    Column("type", String(128)),
    Column("size", Integer),
    *_audit(),
)

file_content = Table(
    "infra_file_content",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("config_id", BigInteger),
    Column("path", String(512)),
    Column("content", LargeBinary),
    *_audit(),
)

# DataSourceConfigDO 标注 @TenantIgnore：没有 tenant_id 列；password 按 EncryptTypeHandler 加密存储
data_source_config = Table(
    "infra_data_source_config",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(100)),
    Column("url", String(1024)),
    Column("username", String(255)),
    Column("password", String(255)),
    *_audit(),
)

ALL_TABLES = (config, api_access_log, api_error_log, file_config, file, file_content, data_source_config)


def required_columns() -> dict[str, list[str]]:
    """启动时只读检查的表与列。"""
    return {table.name: [column.name for column in table.columns] for table in ALL_TABLES}
