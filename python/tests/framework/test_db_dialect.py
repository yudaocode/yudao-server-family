"""数据库方言差异（同 Go 参照 db 包）：连接串、bit(1)/bool、deleted int2、FIND_IN_SET。"""

from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import BigInteger, Column, MetaData, String, Table, select
from sqlalchemy.dialects import mysql, postgresql
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import create_async_engine

from app.framework.db import (
    MYSQL,
    MYSQL_LOCK_NAME_SQL,
    POSTGRESQL,
    Bit,
    Database,
    DatabaseUrlError,
    Deleted,
    NumericId,
    _advisory_lock_key,
    find_in_set,
    not_deleted,
    parse_database_url,
    parse_mysql_url,
)

MY = mysql.dialect()
PG = postgresql.dialect()

table = Table("t_demo", MetaData(), Column("id", BigInteger), Column("websites", String), Column("deleted", Deleted()))


def test_parse_mysql_url_ignores_query() -> None:
    parsed = parse_database_url("mysql://u%40x:p%3Aw@db.local/ruoyi?ignored=1")
    assert parsed.kind == MYSQL
    assert parsed.params == {"host": "db.local", "port": 3306, "user": "u@x", "password": "p:w", "database": "ruoyi"}
    assert parse_mysql_url("mysql://u:p@h:3307/d")["port"] == 3307


@pytest.mark.parametrize("scheme", ["postgres", "postgresql"])
def test_parse_postgres_url(scheme: str) -> None:
    parsed = parse_database_url(f"{scheme}://u:p@h/d?sslmode=require&application_name=yudao")
    assert parsed.kind == POSTGRESQL
    assert parsed.params == {
        "host": "h",
        "port": 5432,
        "user": "u",
        "password": "p",
        "database": "d",
        "ssl": "require",
        "server_settings": {"application_name": "yudao"},
    }


@pytest.mark.parametrize(
    ("url", "port"),
    [
        ("postgres://u:p@h/d", 5432),
        ("postgres://u:p@h:/d", 5432),
        ("postgresql://u:p@h:1/d", 1),
        ("postgres://u:p@h:5433/d", 5433),
        ("postgres://u:p@h:65535/d", 65535),
        ("postgres://u:p@[::1]:6543/d", 6543),
        ("mysql://u:p@h/d", 3306),
        ("mysql://u:p@h:/d", 3306),
        ("mysql://u:p@h:3307/d", 3307),
        # MySQL 保留既有行为：显式 0 取 3306
        ("mysql://u:p@h:0/d", 3306),
    ],
)
def test_parse_url_port(url: str, port: int) -> None:
    assert parse_database_url(url).params["port"] == port


@pytest.mark.parametrize(
    "url",
    [
        "postgres://u:secret@h:0/d",
        "postgresql://u:secret@h:00/d",
        "postgres://u:secret@h/d?sslmode=bogus",
        "postgres://u:secret@h/d?search_path=x",
        "postgres://u:secret@h/d?broken",
        "postgres://u:secret@h/",
        "sqlite://u:secret@h/d",
        "postgres://u:secret@h:99999/d",
    ],
)
def test_parse_invalid_url_hides_password(url: str) -> None:
    with pytest.raises(DatabaseUrlError) as raised:
        parse_database_url(url)
    assert "secret" not in str(raised.value)


def test_parse_mysql_url_rejects_postgres() -> None:
    with pytest.raises(DatabaseUrlError):
        parse_mysql_url("postgres://u:p@h/d")


@pytest.mark.parametrize(
    ("dialect", "value", "expected"),
    [(MY, True, 1), (MY, False, 0), (PG, 1, True), (PG, 0, False), (PG, None, None)],
)
def test_bit_bind(dialect: Dialect, value: Any, expected: Any) -> None:
    assert Bit().process_bind_param(value, dialect) == expected


def test_bit_and_deleted_column_types() -> None:
    assert Bit().load_dialect_impl(PG).compile(dialect=PG) == "BOOLEAN"
    assert Bit().load_dialect_impl(MY).compile(dialect=MY) == "BIT(1)"
    assert Deleted().load_dialect_impl(PG).compile(dialect=PG) == "SMALLINT"
    assert Deleted().load_dialect_impl(MY).compile(dialect=MY) == "BIT(1)"
    # deleted 在两种库上都按 0/1 写入与比较
    assert Deleted().process_bind_param(True, PG) == 1
    assert Deleted().process_bind_param(False, MY) == 0
    assert Bit().process_result_value(b"\x01", MY) is True
    assert Bit().process_result_value(0, PG) is False


def test_numeric_id_reads_int() -> None:
    # system_social_user 等表的主键在 PostgreSQL 是 numeric(20,0)，asyncpg 读出 Decimal
    assert NumericId().process_result_value(Decimal("12"), PG) == 12
    assert type(NumericId().process_result_value(Decimal("12"), PG)) is int
    assert NumericId().process_result_value(None, PG) is None
    assert NumericId().process_result_value(7, MY) == 7


def test_named_lock_names() -> None:
    # MySQL 锁名在服务端拼上库名再取 SHA-1，与 PHP、Node.js 的短信签发锁同一写法；最长 'yudao:' + 17 + ':' + 40 = 64
    assert MYSQL_LOCK_NAME_SQL == (
        "CONCAT('yudao:', :namespace, ':', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', :key)))"
    )
    # PostgreSQL 咨询锁键：同名稳定、落在 bigint 范围内（短信签发沿用 b90cf6d 的名称 sms_code_send_lock:手机号）
    key = _advisory_lock_key("sms_code_send_lock:13900000000")
    assert key == _advisory_lock_key("sms_code_send_lock:13900000000")
    assert key != _advisory_lock_key("sms_code_send_lock:13900000001")
    assert -(2**63) <= key < 2**63


async def test_named_lock_namespace_length() -> None:
    # 命名空间超过 17 个字符时 MySQL 锁名会超过 64 个字符：进入前就拒绝，不连库
    db = Database(create_async_engine("mysql+asyncmy://u:p@127.0.0.1:1/d"), ZoneInfo("Asia/Shanghai"))
    for namespace in ("", "x" * 18):
        with pytest.raises(ValueError, match="命名空间"):
            async with db.locked_transaction(namespace, "13900000000"):
                pass
    await db.dispose()


def _sql(dialect: Dialect, stmt: Any) -> str:
    return str(stmt.compile(dialect=dialect, compile_kwargs={"literal_binds": True}))


def test_find_in_set_per_dialect() -> None:
    stmt = select(table.c.id).where(find_in_set("a.cn", table.c.websites))
    assert "FIND_IN_SET('a.cn', t_demo.websites) > 0" in _sql(MY, stmt)
    assert "POSITION(',' || CAST('a.cn' AS VARCHAR) || ',' IN ',' || t_demo.websites || ',') > 0" in _sql(PG, stmt)
    compiled = select(table.c.id).where(not_deleted(table)).compile(dialect=PG)
    assert "t_demo.deleted = %(deleted_1)s" in str(compiled)
    assert compiled.construct_params() == {"deleted_1": 0}
