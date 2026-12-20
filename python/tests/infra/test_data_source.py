"""infra.datasource：JDBC 地址解析、Connector/J 的 sslMode、主库的展示地址与连不上时的失败（规则同 Go 参照
go/internal/infra/db/jdbc_test.go）。能连上的情形由 HTTP E2E 用本轮专用 MySQL 验证。"""

from __future__ import annotations

import time

import pytest

from app.infra.datasource.jdbc import CONNECT_TIMEOUT, is_connection_ok, mysql_ssl_mode, parse_jdbc_url
from app.infra.datasource.service import ID_MASTER, master_config


@pytest.mark.parametrize(
    ("raw", "kind", "hosts", "database"),
    [
        (
            "jdbc:mysql://127.0.0.1:3306/ruoyi-vue-pro?useSSL=false&serverTimezone=Asia/Shanghai",
            "mysql",
            (("127.0.0.1", 3306),),
            "ruoyi-vue-pro",
        ),
        ("jdbc:mysql://db.example/yudao", "mysql", (("db.example", 3306),), "yudao"),
        ("jdbc:mysql://", "mysql", (("localhost", 3306),), ""),
        ("jdbc:mysql://h1:3307,h2/x", "mysql", (("h1", 3307), ("h2", 3306)), "x"),
        ("jdbc:mysql://[::1]:3310/x%20y", "mysql", (("::1", 3310),), "x y"),
        (
            "jdbc:postgresql://127.0.0.1/yudao?sslmode=disable&currentSchema=s1",
            "postgresql",
            (("127.0.0.1", 5432),),
            "yudao",
        ),
        ("jdbc:postgresql://[::1]/", "postgresql", (("::1", 5432),), ""),
    ],
)
def test_parse_jdbc_url(raw: str, kind: str, hosts: tuple[tuple[str, int], ...], database: str) -> None:
    parsed = parse_jdbc_url(raw)
    assert parsed is not None
    assert (parsed.kind, parsed.hosts, parsed.database) == (kind, hosts, database)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        " jdbc:mysql://h/x",
        "JDBC:MYSQL://h/x",
        "jdbc:oracle:thin:@127.0.0.1:1521:xe",
        "jdbc:sqlserver://h;databaseName=x",
        "jdbc:mysql://user:pw@h/x",
        "jdbc:mysql://address=(host=h)(port=3306)/x",
        "jdbc:mysql://h:0/x",
        "jdbc:mysql://h:70000/x",
        "jdbc:mysql://h:abc/x",
        "jdbc:mysql://[::1/x",
        "jdbc:mysql://h/x?a=%zz",
        "jdbc:mysql://h/x%zz",
    ],
)
def test_parse_jdbc_url_unsupported(raw: str) -> None:
    assert parse_jdbc_url(raw) is None


@pytest.mark.parametrize(
    ("query", "mode"),
    [
        ("", "PREFERRED"),
        ("useSSL=false", "DISABLED"),
        ("useSSL=true", "REQUIRED"),
        ("sslMode=DISABLED&useSSL=true", "DISABLED"),
        ("sslMode=required", "REQUIRED"),
        ("sslMode=VERIFY_CA", "VERIFY_CA"),
        ("sslMode=PREFERRED&useSSL=false", "PREFERRED"),
    ],
)
def test_mysql_ssl_mode(query: str, mode: str) -> None:
    parsed = parse_jdbc_url("jdbc:mysql://h/x?" + query)
    assert parsed is not None
    assert mysql_ssl_mode(parsed) == mode


def test_master_config() -> None:
    config = master_config(
        "mysql://ro%20ot:secret-pw@127.0.0.1:3306/yudao?charset=utf8mb4&tls=custom&password=leak&timezone=Asia%2FShanghai"
    )
    assert config is not None
    assert (config.id, config.name, config.username, config.password) == (ID_MASTER, "master", "ro ot", None)
    assert config.url == "jdbc:mysql://127.0.0.1:3306/yudao?charset=utf8mb4&timezone=Asia%2FShanghai"
    assert "secret" not in repr(config)
    config = master_config("postgresql://u:secret-pw@127.0.0.1:5432/yudao?sslmode=disable&password=leak")
    assert config is not None
    assert (config.username, config.url) == ("u", "jdbc:postgresql://127.0.0.1:5432/yudao?sslmode=disable")
    for raw in ("", "redis://u:p@h/0", "mysql:///db", "postgres:///db", "::"):
        assert master_config(raw) is None


async def test_unsupported_and_unreachable() -> None:
    assert not await is_connection_ok("jdbc:oracle:thin:@127.0.0.1:1521:xe", "u", "p")
    start = time.monotonic()
    for raw in ("jdbc:mysql://127.0.0.1:1/x", "jdbc:postgresql://127.0.0.1:1/x"):
        assert not await is_connection_ok(raw, "u", "p")
    assert time.monotonic() - start < 2 * CONNECT_TIMEOUT
