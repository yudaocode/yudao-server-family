"""system 模块共用的表映射（SQLAlchemy Core，只列本模块用到的列）。表结构以仓库根 sql/ 为准，应用不建表、不改表。

忽略租户的表（Java @TenantIgnore 实体，没有 tenant_id 列）：
- system_tenant：TenantDO 标注 @TenantIgnore，租户本身不属于任何租户；
- system_menu：MenuDO 标注 @TenantIgnore，菜单全局共享，按角色菜单授权到租户；
- system_oauth2_client：OAuth2ClientDO 标注 @TenantIgnore，客户端全局共享。
其余表带 tenant_id，查询、更新、删除都经 TenantScope 加条件。
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, Integer, MetaData, SmallInteger, String, Table

from app.framework.db import Bit, LocalDateTime

metadata = MetaData()


def _audit() -> list[Column[object]]:
    return [
        Column("creator", String(64)),
        Column("create_time", LocalDateTime()),
        Column("updater", String(64)),
        Column("update_time", LocalDateTime()),
        Column("deleted", Bit()),
    ]


tenant = Table(
    "system_tenant",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(30)),
    Column("contact_user_id", BigInteger),
    Column("contact_name", String(30)),
    Column("contact_mobile", String(500)),
    Column("status", SmallInteger),
    Column("websites", String(1024)),
    Column("package_id", BigInteger),
    Column("expire_time", LocalDateTime()),
    Column("account_count", Integer),
    *_audit(),
)

users = Table(
    "system_users",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("username", String(30)),
    Column("password", String(100)),
    Column("nickname", String(30)),
    Column("dept_id", BigInteger),
    Column("email", String(50)),
    Column("avatar", String(512)),
    Column("status", SmallInteger),
    Column("login_ip", String(50)),
    Column("login_date", LocalDateTime()),
    *_audit(),
    Column("tenant_id", BigInteger),
)

oauth2_client = Table(
    "system_oauth2_client",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("client_id", String(255)),
    Column("status", SmallInteger),
    Column("access_token_validity_seconds", Integer),
    Column("refresh_token_validity_seconds", Integer),
    *_audit(),
)

oauth2_access_token = Table(
    "system_oauth2_access_token",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", BigInteger),
    Column("user_type", SmallInteger),
    Column("user_info", String(512)),
    Column("access_token", String(255)),
    Column("refresh_token", String(32)),
    Column("client_id", String(255)),
    Column("scopes", String(255)),
    Column("expires_time", LocalDateTime()),
    *_audit(),
    Column("tenant_id", BigInteger),
)

oauth2_refresh_token = Table(
    "system_oauth2_refresh_token",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", BigInteger),
    Column("refresh_token", String(32)),
    Column("user_type", SmallInteger),
    Column("client_id", String(255)),
    Column("scopes", String(255)),
    Column("expires_time", LocalDateTime()),
    *_audit(),
    Column("tenant_id", BigInteger),
)

login_log = Table(
    "system_login_log",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("log_type", BigInteger),
    Column("trace_id", String(64)),
    Column("user_id", BigInteger),
    Column("user_type", SmallInteger),
    Column("username", String(50)),
    Column("result", SmallInteger),
    Column("user_ip", String(50)),
    Column("user_agent", String(512)),
    *_audit(),
    Column("tenant_id", BigInteger),
)

user_role = Table(
    "system_user_role",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", BigInteger),
    Column("role_id", BigInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

role = Table(
    "system_role",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(30)),
    Column("code", String(100)),
    Column("status", SmallInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

role_menu = Table(
    "system_role_menu",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("role_id", BigInteger),
    Column("menu_id", BigInteger),
    *_audit(),
    Column("tenant_id", BigInteger),
)

menu = Table(
    "system_menu",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", String(50)),
    Column("permission", String(100)),
    Column("type", SmallInteger),
    Column("sort", Integer),
    Column("parent_id", BigInteger),
    Column("path", String(200)),
    Column("icon", String(100)),
    Column("component", String(255)),
    Column("component_name", String(255)),
    Column("status", SmallInteger),
    Column("visible", Bit()),
    Column("keep_alive", Bit()),
    Column("always_show", Bit()),
    *_audit(),
)

ALL_TABLES = (
    tenant,
    users,
    oauth2_client,
    oauth2_access_token,
    oauth2_refresh_token,
    login_log,
    user_role,
    role,
    role_menu,
    menu,
)


def required_columns() -> dict[str, list[str]]:
    """启动时只读检查的表与列。"""
    return {table.name: [column.name for column in table.columns] for table in ALL_TABLES}
