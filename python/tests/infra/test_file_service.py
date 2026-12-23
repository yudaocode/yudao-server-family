"""FileService 上传与删除的顺序，对照 Java FileServiceImpl#createFile、#deleteFile、#deleteFileList（9be291b8）：
上传先提交内容再登记记录，登记失败时内容保留；删除逐个校验路径并删除存储内容，全部成功后才删除记录，中途出错时已删的
内容不恢复、记录全部保留。
本地存储用真实目录，数据库只记录语句的先后与提交。"""

from __future__ import annotations

import contextlib
import io
from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import pytest

from app.framework.common.exception import ServiceException
from app.framework.db import Database
from app.infra.enums import FILE_NOT_EXISTS, FILE_PATH_INVALID
from app.infra.file import repository
from app.infra.file.client import DbClient, LocalClient
from app.infra.file.config_service import FileConfigService
from app.infra.file.service import FileService, NoConfigIdError

NOW = datetime(2026, 12, 23)
LOCAL, DB = 1, 2


class FakeSession:
    def __init__(self, events: list[Any]) -> None:
        self._events = events

    @contextlib.asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield
        self._events.append("commit")


class FakeDatabase:
    def __init__(self, events: list[Any]) -> None:
        self._events = events

    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[FakeSession]:
        yield FakeSession(self._events)

    def now(self) -> datetime:
        return NOW


async def test_upload_commits_content_before_record(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[Any] = []

    class Configs:
        async def get_master_file_client(self) -> DbClient:
            return DbClient(DB, "http://it")

    async def insert_content(_: DbClient, session: Any, data: bytes, path: str, now: datetime, operator: int) -> None:
        events.append(("content", data, path))

    async def insert_file(session: Any, values: dict[str, Any], now: datetime, operator: int) -> int:
        events.append(("record", values["path"], values["url"]))
        if values["name"] == "bad.txt":
            raise OSError("登记失败")
        return 1

    monkeypatch.setattr(DbClient, "insert", insert_content)
    monkeypatch.setattr(repository, "insert_file", insert_file)
    service = FileService(cast(Database, FakeDatabase(events)), cast(FileConfigService, Configs()))
    path = NOW.strftime("%Y%m%d") + "/a.txt"
    url = f"http://it/admin-api/infra/file/{DB}/get/{path}"
    assert await service.create_file(7, io.BytesIO(b"hello"), 5, "a.txt", None) == url
    assert events == [("content", b"hello", path), "commit", ("record", path, url), "commit"]
    events.clear()
    with pytest.raises(OSError, match="登记失败"):
        await service.create_file(7, io.BytesIO(b"hello"), 5, "bad.txt", None)
    assert [event if isinstance(event, str) else event[0] for event in events] == ["content", "commit", "record"]


class Files:
    """infra_file 的几行与两种存储器；events 依次记录 DB 内容的删除、记录的删除与提交。"""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch, *rows: dict[str, Any]) -> None:
        self.base = base
        self.events: list[Any] = []
        self.rows = [{"id": number, "config_id": LOCAL, **row} for number, row in enumerate(rows, 1)]
        clients: dict[int, LocalClient | DbClient] = {
            LOCAL: LocalClient(LOCAL, str(base), "http://it"),
            DB: DbClient(DB, "http://it"),
        }

        class Configs:
            async def get_file_client(self, config_id: int) -> LocalClient | DbClient:
                return clients[config_id]

        async def select_file(_: Any, file_id: int) -> dict[str, Any] | None:
            return next((row for row in self.rows if row["id"] == file_id), None)

        async def select_files(_: Any, ids: Sequence[int]) -> list[dict[str, Any]]:
            return [row for row in self.rows if row["id"] in ids]

        async def delete_files(_: Any, ids: Sequence[int], now: datetime, operator: int | None) -> None:
            self.events.append(("records", list(ids), now, operator, self.contents()))

        async def delete_content(_: DbClient, session: Any, path: str) -> None:
            self.events.append(("content", path))

        monkeypatch.setattr(repository, "select_file", select_file)
        monkeypatch.setattr(repository, "select_files", select_files)
        monkeypatch.setattr(repository, "delete_files", delete_files)
        monkeypatch.setattr(DbClient, "delete", delete_content)
        for name in ("a.txt", "b.txt", "c.txt"):
            (base / name).write_text(name)
        self.service = FileService(cast(Database, FakeDatabase(self.events)), cast(FileConfigService, Configs()))

    def contents(self) -> list[str]:
        return sorted(path.name for path in self.base.iterdir())


async def test_delete_list_removes_contents_then_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = Files(tmp_path, monkeypatch, {"path": "a.txt"}, {"path": "db.txt", "config_id": DB}, {"path": "b.txt"})
    await files.service.delete_file_list(7, [3, 1, 2, 99])
    # DB 内容单独提交；全部内容删完才按请求的编号删除一次记录
    assert files.events == [("content", "db.txt"), "commit", ("records", [3, 1, 2, 99], NOW, 7, ["c.txt"]), "commit"]


@pytest.mark.parametrize(
    ("bad", "error"),
    [
        ({"path": "../b.txt"}, ServiceException),
        ({"path": "b.txt", "config_id": None}, NoConfigIdError),
        ({"path": "b.txt", "config_id": 99}, KeyError),
    ],
    ids=["path", "no-config-id", "client"],
)
async def test_delete_list_stops_at_first_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[str, Any], error: type[Exception]
) -> None:
    files = Files(tmp_path, monkeypatch, {"path": "a.txt"}, {"path": "db.txt", "config_id": DB}, bad, {"path": "c.txt"})
    with pytest.raises(error) as raised:
        await files.service.delete_file_list(7, [1, 2, 3, 4])
    if isinstance(raised.value, ServiceException):
        assert raised.value.code == FILE_PATH_INVALID.code
    # 出错之前的内容已删（DB 内容已提交），之后的还在，记录一条都不删
    assert files.events == [("content", "db.txt"), "commit"]
    assert files.contents() == ["b.txt", "c.txt"]


async def test_delete_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = Files(tmp_path, monkeypatch, {"path": "a.txt"}, {"path": "b.txt"}, {"path": "../c.txt"})
    await files.service.delete_file(7, 1)
    deleted = [("records", [1], NOW, 7, ["b.txt", "c.txt"]), "commit"]
    assert files.events == deleted

    def fail(_: LocalClient, path: str) -> None:
        raise OSError(path)

    # 删除内容失败、路径不合法、记录不存在：都不删记录
    monkeypatch.setattr(LocalClient, "delete", fail)
    with pytest.raises(OSError, match=r"b\.txt"):
        await files.service.delete_file(7, 2)
    for file_id, code in ((3, FILE_PATH_INVALID), (99, FILE_NOT_EXISTS)):
        with pytest.raises(ServiceException) as raised:
            await files.service.delete_file(7, file_id)
        assert raised.value.code == code.code
    assert files.events == deleted and files.contents() == ["b.txt", "c.txt"]
