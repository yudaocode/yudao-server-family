"""数据库连接串：`YUDAO_DATABASE_URL` 按协议解析为 asyncmy、asyncpg、oracledb 的连接参数。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from app.framework.db.db_type import MYSQL, ORACLE, POSTGRESQL, SQLSERVER


class DatabaseUrlError(ValueError):
    """连接串格式错误。错误信息只写固定格式说明，不回显原地址（避免把密码写进日志）。"""


_URL_FORMAT = (
    "数据库地址格式应为 mysql://用户:密码@主机:端口/库名、postgres://用户:密码@主机:端口/库名"
    "、oracle://用户:密码@主机:端口/服务名 或 sqlserver://用户:密码@主机:端口/库名"
)
# PostgreSQL 连接串接受的参数（同 libpq 写法）；sslmode 原样交给 asyncpg
_PG_SSL_MODES = ("disable", "allow", "prefer", "require", "verify-ca", "verify-full")


@dataclass(frozen=True)
class DatabaseUrl:
    """`YUDAO_DATABASE_URL` 解析结果：kind 见 db_type，params 是驱动（asyncmy、asyncpg、oracledb）的连接参数。
    SQL Server 的驱动只收连接串，params 另带 query（ODBC 关键字），由 SQLAlchemy 拼接。"""

    kind: str
    params: dict[str, Any]


def parse_database_url(raw_url: str) -> DatabaseUrl:
    """解析 `mysql://用户:密码@主机:端口/库名`（查询参数不使用）、`postgres://`（`postgresql://`）
    `用户:密码@主机:端口/库名[?sslmode=…&application_name=…]`、`oracle://用户:密码@主机:端口/服务名` 或
    `sqlserver://用户:密码@主机:端口/库名[?encrypt=…&trustServerCertificate=…]`。"""
    try:
        parts = urlsplit(raw_url)
        port = parts.port
    except ValueError as error:
        raise DatabaseUrlError(_URL_FORMAT) from error
    if parts.scheme not in ("mysql", "postgres", "postgresql", "oracle", "sqlserver") or not parts.hostname:
        raise DatabaseUrlError(_URL_FORMAT)
    database = parts.path.lstrip("/")
    if not database:
        raise DatabaseUrlError("数据库地址缺少库名")
    params: dict[str, Any] = {
        "host": parts.hostname,
        "user": unquote(parts.username or ""),
        "password": unquote(parts.password or ""),
        "database": unquote(database),
    }
    if parts.scheme == "mysql":
        # MySQL 保留既有行为：未写端口与显式 0 都取 3306
        return DatabaseUrl(MYSQL, {**params, "port": port or 3306})
    if parts.scheme == "oracle":
        if port == 0 or parts.query:
            raise DatabaseUrlError("Oracle 地址的端口不能为 0，且不支持查询参数")
        params["service_name"] = params.pop("database")
        return DatabaseUrl(ORACLE, {**params, "port": 1521 if port is None else port})
    if parts.scheme == "sqlserver":
        if port == 0:
            raise DatabaseUrlError("SQL Server 地址的端口不能为 0")
        return DatabaseUrl(
            SQLSERVER, {**params, "port": 1433 if port is None else port, "query": _sql_server_query(parts.query)}
        )
    if port == 0:
        # 只有未写端口才取默认 5432；显式 0 是配置错误，不改连默认端口上的另一个实例
        raise DatabaseUrlError("PostgreSQL 地址的端口不能为 0")
    params["port"] = 5432 if port is None else port
    try:
        query = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=bool(parts.query))
    except ValueError as error:
        raise DatabaseUrlError(_URL_FORMAT) from error
    for key, value in query:
        if key == "sslmode" and value in _PG_SSL_MODES:
            params["ssl"] = value
        elif key == "application_name":
            params["server_settings"] = {"application_name": value}
        else:
            raise DatabaseUrlError("PostgreSQL 地址只支持 sslmode、application_name 参数")
    return DatabaseUrl(POSTGRESQL, params)


def _sql_server_query(query: str) -> dict[str, str]:
    """SQL Server 的加密参数，名称与取值同 JDBC 连接串，转成 ODBC 的写法；不写时用驱动默认值（加密并校验证书）。"""
    keywords: dict[str, str] = {}
    for key, value in parse_qsl(query, keep_blank_values=True):
        if key == "encrypt" and value in ("true", "false", "strict"):
            keywords["Encrypt"] = {"true": "yes", "false": "no"}.get(value, value)
        elif key == "trustServerCertificate" and value in ("true", "false"):
            keywords["TrustServerCertificate"] = "yes" if value == "true" else "no"
        else:
            raise DatabaseUrlError("SQL Server 地址只支持 encrypt、trustServerCertificate 参数")
    return keywords


def parse_mysql_url(raw_url: str) -> dict[str, Any]:
    """解析 `mysql://用户:密码@主机:端口/库名`，返回 asyncmy 的连接参数。"""
    parsed = parse_database_url(raw_url)
    if parsed.kind != MYSQL:
        raise DatabaseUrlError("数据库地址格式应为 mysql://用户:密码@主机:端口/库名")
    return parsed.params
