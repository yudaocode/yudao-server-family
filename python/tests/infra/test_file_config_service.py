"""FileConfigService 取客户端，对照 Java FileConfigServiceImpl 的 clientCache 与 FileClientFactoryImpl（9be291b8）。"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, cast
from unittest.mock import Mock

import pytest

from app.framework.db import Database
from app.infra.file import repository
from app.infra.file.client import (
    DbClient,
    FtpClient,
    LocalClient,
    SftpClient,
    StorageMismatchError,
    parse_client_config,
)
from app.infra.file.config_service import FileClientMissingError, FileConfigService

DB, LOCAL = 1, 10
LOCAL_CONFIG = {"basePath": "/tmp/it", "domain": "http://local"}


class FakeSession:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    @contextlib.asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield
        self._events.append("commit")


class FakeDatabase:
    def __init__(self) -> None:
        self.events: list[str] = []

    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[FakeSession]:
        yield FakeSession(self.events)

    def now(self) -> datetime:
        return datetime(2026, 12, 23)


def _row(config_id: int, domain: str) -> dict[str, Any]:
    return {"id": config_id, "storage": DB, "config": parse_client_config(DB, {"domain": domain}).to_json()}


def _service(monkeypatch: pytest.MonkeyPatch, rows: dict[int, dict[str, Any]], master: int = 0) -> FileConfigService:
    async def select_config(_: Any, config_id: int) -> dict[str, Any] | None:
        return rows.get(config_id)

    async def select_master_configs(_: Any) -> list[dict[str, Any]]:
        return [rows[master]]

    monkeypatch.setattr(repository, "select_config", select_config)
    monkeypatch.setattr(repository, "select_master_configs", select_master_configs)
    return FileConfigService(cast(Database, FakeDatabase()))


async def test_deleted_config_keeps_used_client(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = {1: _row(1, "http://a"), 2: _row(2, "http://b"), 3: _row(3, "http://c")}
    service = _service(monkeypatch, rows, master=2)
    # 改配置后立即按新配置
    assert await service.get_file_client(1) == DbClient(1, "http://a")
    rows[1] = _row(1, "http://a2")
    assert await service.get_file_client(1) == DbClient(1, "http://a2")
    assert await service.get_master_file_client() == DbClient(2, "http://b")
    rows.clear()
    # 删除后：用过的（含作为主配置用过的）仍可用，没用过的按系统异常；别的进程（新的实例）没有用过
    assert await service.get_file_client(1) == DbClient(1, "http://a2")
    assert await service.get_file_client(2) == DbClient(2, "http://b")
    for other, config_id in ((service, 3), (FileConfigService(cast(Database, FakeDatabase())), 1)):
        with pytest.raises(FileClientMissingError):
            await other.get_file_client(config_id)


async def test_used_db_client_keeps_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = {1: _row(1, "http://a")}
    service = _service(monkeypatch, rows)
    await service.get_file_client(1)
    # 第一次修改只有 storage 变（配置按原来的 DB 解析）：用过的仍是 DB 存储器，没用过的构造失败
    rows[1] = {**_row(1, "http://b"), "storage": LOCAL}
    assert await service.get_file_client(1) == DbClient(1, "http://b")
    fresh = FileConfigService(cast(Database, FakeDatabase()))
    with pytest.raises(StorageMismatchError):
        await fresh.get_file_client(1)
    # 再次修改后配置也是 LOCAL：用过的还是 DB 存储器，能读取、删除，上传写入内容后才失败；没用过的是 LOCAL
    rows[1]["config"] = parse_client_config(LOCAL, LOCAL_CONFIG).to_json()
    assert await service.get_file_client(1) == DbClient(1, None)
    assert isinstance(await fresh.get_file_client(1), LocalClient)

    async def insert(_: DbClient, session: Any, data: bytes, path: str, now: datetime, operator: int) -> None:
        database.events.append("content")

    monkeypatch.setattr(DbClient, "insert", insert)
    database = cast(FakeDatabase, service._db)
    with pytest.raises(StorageMismatchError):
        await service.test_file_config(7, 1)
    assert database.events == ["content", "commit"]
    rows.clear()
    assert await service.get_file_client(1) == DbClient(1, None)


@pytest.mark.parametrize("client", [FtpClient, SftpClient])
async def test_remote_client_is_used_after_connected(monkeypatch: pytest.MonkeyPatch, client: type) -> None:
    """FTP、SFTP 首次连不上不固定存储器类型（FileClientFactoryImpl 初始化成功后才放进 clients）；连上过的才固定，
    之后不再另外连接。"""
    storage = {FtpClient: 11, SftpClient: 12}[client]
    config = {"host": "h", "port": 21, "username": "u", "password": "p", "mode": "Passive", **LOCAL_CONFIG}
    remote = {"id": 1, "storage": storage, "config": parse_client_config(storage, config).to_json()}
    local = {"id": 1, "storage": LOCAL, "config": parse_client_config(LOCAL, LOCAL_CONFIG).to_json()}
    rows = {1: remote}
    service = _service(monkeypatch, rows)
    check = Mock(side_effect=ConnectionRefusedError)
    monkeypatch.setattr(client, "check", check)
    with pytest.raises(ConnectionRefusedError):
        await service.get_file_client(1)
    rows.clear()
    with pytest.raises(FileClientMissingError):
        await service.get_file_client(1)
    rows[1] = local
    assert isinstance(await service.get_file_client(1), LocalClient)

    service = _service(monkeypatch, rows)
    check.reset_mock(side_effect=True)
    rows[1] = remote
    for _ in range(2):
        assert isinstance(await service.get_file_client(1), client)
    check.assert_called_once_with()
    rows[1] = local
    with pytest.raises(StorageMismatchError):
        await service.get_file_client(1)


async def test_used_local_client_needs_own_config(monkeypatch: pytest.MonkeyPatch) -> None:
    local = {"id": 1, "storage": LOCAL, "config": parse_client_config(LOCAL, LOCAL_CONFIG).to_json()}
    rows = {1: local}
    service = _service(monkeypatch, rows)
    used = await service.get_file_client(1)
    # 配置换成 DB 类型后，LOCAL 存储器读不到 basePath，不能再用，也不改成 DB 存储器；换回来后恢复
    rows[1] = _row(1, "http://a")
    with pytest.raises(StorageMismatchError):
        await service.get_file_client(1)
    rows[1] = {**local, "storage": DB}
    assert await service.get_file_client(1) == used
