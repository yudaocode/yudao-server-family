"""infra.datasource：JDBC 地址解析、Connector/J 的 sslMode、主库的展示地址与连不上时的失败（规则同 Go 参照
go/internal/infra/db/jdbc_test.go）。能连上的情形由 HTTP E2E 用本轮专用 MySQL 验证。"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

import pytest

from app.framework.db.encryptor import DEFAULT_ENCRYPTOR_PASSWORD, DecryptError, Encryptor
from app.infra.datasource import service as datasource_service
from app.infra.datasource.jdbc import CONNECT_TIMEOUT, is_connection_ok, mysql_ssl_mode, parse_jdbc_url
from app.infra.datasource.schemas import DataSourceConfigSaveReqVO
from app.infra.datasource.service import ID_MASTER, DataSourceConfigService, master_config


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
    config = master_config("oracle://u:secret-pw@h:1521/XEPDB1")
    assert config is not None
    assert (config.username, config.url) == ("u", "jdbc:oracle:thin:@//h:1521/XEPDB1")
    for raw in ("", "redis://u:p@h/0", "mysql:///db", "postgres:///db", "oracle:///db", "::"):
        assert master_config(raw) is None


async def test_unsupported_and_unreachable() -> None:
    assert not await is_connection_ok("jdbc:oracle:thin:@127.0.0.1:1521:xe", "u", "p")
    start = time.monotonic()
    for raw in ("jdbc:mysql://127.0.0.1:1/x", "jdbc:postgresql://127.0.0.1:1/x"):
        assert not await is_connection_ok(raw, "u", "p")
    assert time.monotonic() - start < 2 * CONNECT_TIMEOUT


class _Database:
    """只提供会话与时间，读写由替换后的仓储函数记录。"""

    def now(self) -> datetime:
        return datetime(2026, 12, 23)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[_Database]:
        yield self

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield


def _service(monkeypatch: pytest.MonkeyPatch, password: str | None) -> tuple[DataSourceConfigService, list[str]]:
    """库里有一行 password 列为给定内容的配置；返回服务与按先后记下的动作。"""
    actions: list[str] = []

    async def select_by_id(_session: Any, config_id: int) -> dict[str, Any]:
        return {"id": config_id, "name": "n", "url": "u", "username": "u", "password": password, "create_time": None}

    def record(action: str) -> Any:
        async def call(*_args: Any) -> bool:
            actions.append(action)
            return True

        return call

    monkeypatch.setattr(datasource_service.repository, "select_by_id", select_by_id)
    monkeypatch.setattr(datasource_service.repository, "update_by_id", record("update"))
    monkeypatch.setattr(datasource_service.repository, "delete_by_ids", record("delete"))
    monkeypatch.setattr(datasource_service, "is_connection_ok", record("connect"))
    database: Any = _Database()
    return DataSourceConfigService(database, Encryptor(DEFAULT_ENCRYPTOR_PASSWORD), ""), actions


_UPDATE = DataSourceConfigSaveReqVO(id=1, name="n", url="u", username="u", password="p")


@pytest.mark.parametrize("password", ["not-a-cipher", "00", "0" * 32, ""])
async def test_malformed_password_blocks_update_and_delete(monkeypatch: pytest.MonkeyPatch, password: str) -> None:
    """Java 的真实 Service、Mapper 在 H2 上实跑：这些密文都在存在校验时抛异常，不校验连接也不写库。"""
    service, actions = _service(monkeypatch, password)
    with pytest.raises(DecryptError):
        await service.update_data_source_config(1, _UPDATE)
    with pytest.raises(DecryptError):
        await service.delete_data_source_config(1, 1)
    assert actions == []


@pytest.mark.parametrize("plain", ["pw", None])
async def test_readable_password_updates_and_deletes(monkeypatch: pytest.MonkeyPatch, plain: str | None) -> None:
    """合法密文与 NULL 列照常更新、删除（同上实跑）。"""
    password = Encryptor(DEFAULT_ENCRYPTOR_PASSWORD).encrypt_base64(plain) if plain else None
    service, actions = _service(monkeypatch, password)
    await service.update_data_source_config(1, _UPDATE)
    await service.delete_data_source_config(1, 1)
    assert actions == ["connect", "update", "delete"]
