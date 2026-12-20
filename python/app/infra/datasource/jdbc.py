"""数据源连接校验（Java JdbcUtils#isConnectionOK：DriverManager 能建立连接即成功），规则同 Go 参照 `internal/infra/db`。

只支持 `jdbc:mysql://`（asyncmy）与 `jdbc:postgresql://`（asyncpg），其它地址一律连不上。
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import ssl
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, unquote

import asyncmy
import asyncpg

# 连接校验的总时限（Java 走 JDBC 驱动的默认值：Connector/J 不限时，pgjdbc 10 秒）
CONNECT_TIMEOUT = 5.0

_PREFIXES = (("jdbc:mysql://", "mysql", 3306), ("jdbc:postgresql://", "postgresql", 5432))


@dataclass(frozen=True, slots=True)
class JdbcUrl:
    kind: str  # mysql、postgresql
    hosts: tuple[tuple[str, int], ...]
    database: str
    params: dict[str, list[str]]

    def param(self, name: str) -> str:
        """url.Values#Get：第一个值，缺省为空串。"""
        values = self.params.get(name)
        return values[0] if values else ""


def _split_host_port(item: str, default_port: int) -> tuple[str, int] | None:
    host, port_text = item, ""
    if item.startswith("["):
        end = item.find("]")
        if end < 0:
            return None
        host, port_text = item[1:end], item[end + 1 :]
        if port_text:
            if not port_text.startswith(":"):
                return None
            port_text = port_text[1:]
    elif ":" in item:
        host, _, port_text = item.rpartition(":")
    port = default_port
    if port_text:
        if not port_text.isascii() or not port_text.isdigit():
            return None
        port = int(port_text)
        if port <= 0 or port > 65535:
            return None
    return host or "localhost", port


_BAD_ESCAPE = re.compile(r"%(?![0-9A-Fa-f]{2})")


def _parse_query(query: str) -> dict[str, list[str]] | None:
    """url.ParseQuery 的严格程度：`%` 转义不合法或含 `;` 时整体失败。"""
    if ";" in query or _BAD_ESCAPE.search(query):
        return None
    return parse_qs(query, keep_blank_values=True)


def parse_jdbc_url(raw: str) -> JdbcUrl | None:
    """按 Connector/J 与 pgjdbc 的常见写法解析：`jdbc:类型://主机[:端口][,主机[:端口]…][/库名][?参数]`。主机为空时是
    localhost，端口默认 3306、5432；IPv6 主机写在方括号里。前缀区分大小写、不去空白。其它写法（Connector/J 的
    `address=(…)`、带 `用户@` 的主机）不支持，按无法连接处理。"""
    matched = next((item for item in _PREFIXES if raw.startswith(item[0])), None)
    if matched is None:
        return None
    prefix, kind, default_port = matched
    rest, _, query = raw[len(prefix) :].partition("?")
    params = _parse_query(query)
    if params is None:
        return None
    authority, _, database = rest.partition("/")
    if any(ch in authority for ch in "@()") or _BAD_ESCAPE.search(database):
        return None
    hosts = []
    for item in authority.split(","):
        host = _split_host_port(item, default_port)
        if host is None:
            return None
        hosts.append(host)
    return JdbcUrl(kind, tuple(hosts), unquote(database, errors="strict"), params)


def _no_verify_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def mysql_ssl_mode(url: JdbcUrl) -> str:
    """Connector/J 的 sslMode（默认 PREFERRED；旧参数 useSSL=false 即 DISABLED、useSSL=true 即 REQUIRED），大写。"""
    mode = url.param("sslMode").upper()
    if mode:
        return mode
    return {"false": "DISABLED", "true": "REQUIRED"}.get(url.param("useSSL").lower(), "PREFERRED")


def _mysql_ssl(mode: str) -> ssl.SSLContext | None:
    """DISABLED 不加密；PREFERRED、REQUIRED 加密不校验证书（PREFERRED 失败时另以明文重试，见 _connect_mysql）；
    VERIFY_CA 校验证书链；VERIFY_IDENTITY 再校验主机名。"""
    if mode == "DISABLED":
        return None
    if mode == "VERIFY_IDENTITY":
        return ssl.create_default_context()
    if mode == "VERIFY_CA":
        context = ssl.create_default_context()
        context.check_hostname = False
        return context
    return _no_verify_context()


async def _connect_mysql(url: JdbcUrl, host: str, port: int, username: str, password: str) -> Any:
    mode = mysql_ssl_mode(url)
    attempts = [_mysql_ssl(mode)]
    if mode not in ("DISABLED", "REQUIRED", "VERIFY_CA", "VERIFY_IDENTITY"):
        # PREFERRED（含不认识的取值）：服务端不支持 TLS 时 Connector/J 退回明文；asyncmy 带上 ssl 后总是要求 TLS
        attempts.append(None)
    error: BaseException | None = None
    for context in attempts:
        try:
            conn = await asyncmy.connect(
                host=host,
                port=port,
                user=username,
                password=password,
                database=url.database or None,
                connect_timeout=CONNECT_TIMEOUT,
                ssl=context,
            )
        except Exception as exc:
            error = exc
            continue
        return conn
    assert error is not None
    raise error


async def _close_mysql(conn: Any) -> None:
    with contextlib.suppress(Exception):
        await conn.ensure_closed()


async def _connect_postgresql(url: JdbcUrl, host: str, port: int, username: str, password: str) -> Any:
    """pgjdbc 的 sslmode（默认 prefer；只写 ssl=true 时为 verify-full）原样交给 asyncpg；currentSchema 作为
    search_path、ApplicationName 作为 application_name，其余参数不转换。库名为空时与 pgjdbc 一样用用户名。"""
    sslmode = url.param("sslmode") or ("verify-full" if url.param("ssl").lower() == "true" else "prefer")
    settings: dict[str, str] = {}
    if schema := url.param("currentSchema"):
        settings["search_path"] = schema
    if name := url.param("ApplicationName"):
        settings["application_name"] = name
    options: dict[str, Any] = {"server_settings": settings} if settings else {}
    return await asyncpg.connect(
        host=host,
        port=port,
        user=username,
        password=password,
        database=url.database or username,
        ssl=sslmode,
        timeout=CONNECT_TIMEOUT,
        **options,
    )


async def _close_postgresql(conn: Any) -> None:
    with contextlib.suppress(Exception):
        await conn.close(timeout=1)


async def _first_connection(url: JdbcUrl, username: str, password: str) -> Any:
    """多个主机依次尝试，返回第一条连上的连接；都失败时抛出最后一个错误。"""
    connect = _connect_mysql if url.kind == "mysql" else _connect_postgresql
    error: Exception | None = None
    for host, port in url.hosts:
        try:
            return await connect(url, host, port, username, password)
        except Exception as exc:
            error = exc
    assert error is not None
    raise error


async def is_connection_ok(raw_url: str, username: str, password: str) -> bool:
    """JdbcUtils#isConnectionOK：能建立连接即为成功，任何错误都按失败；多个主机依次尝试，总时限 CONNECT_TIMEOUT。"""
    try:
        url = parse_jdbc_url(raw_url)
    except UnicodeDecodeError:
        return False
    if url is None:
        return False
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT):
            conn = await _first_connection(url, username, password)
    except Exception:
        return False
    await (_close_mysql if url.kind == "mysql" else _close_postgresql)(conn)
    return True


@dataclass(frozen=True, slots=True)
class JdbcConnection:
    """数据源上的一条只读查询连接（代码生成读取表结构）。fetch 的占位符按方言：MySQL `%s`、PostgreSQL `$1`。"""

    kind: str
    conn: Any

    async def fetch(self, sql: str, params: Sequence[Any]) -> list[tuple[Any, ...]]:
        if self.kind == "mysql":
            async with self.conn.cursor() as cursor:
                await cursor.execute(sql, tuple(params) or None)
                return [tuple(row) for row in await cursor.fetchall()]
        return [tuple(row) for row in await self.conn.fetch(sql, *params)]


@contextlib.asynccontextmanager
async def open_connection(raw_url: str, username: str, password: str | None) -> AsyncIterator[JdbcConnection]:
    """按数据源配置建立连接（同 is_connection_ok 的地址规则与时限），用完关闭。地址不支持或连不上时抛
    DataSourceConnectError（系统异常，同 Java 的 Generator 建连失败）。"""
    try:
        url = parse_jdbc_url(raw_url)
    except UnicodeDecodeError:
        url = None
    if url is None:
        raise DataSourceConnectError("代码生成只支持读取 jdbc:mysql://、jdbc:postgresql:// 数据源的表结构")
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT):
            conn = await _first_connection(url, username, password or "")
    except Exception as error:
        raise DataSourceConnectError(f"连接数据源失败（{type(error).__name__}）") from None
    try:
        yield JdbcConnection(url.kind, conn)
    finally:
        await (_close_mysql if url.kind == "mysql" else _close_postgresql)(conn)


class DataSourceConnectError(RuntimeError):
    """数据源地址不支持或连不上（错误信息不带地址与凭据）。"""
