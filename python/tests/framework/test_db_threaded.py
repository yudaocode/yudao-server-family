"""同步驱动的线程适配：用标准库 sqlite3 真实执行。check_same_thread 打开，跨线程使用连接时驱动会直接报错。"""

import asyncio
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.dialects import registry
from sqlalchemy.dialects.sqlite.pysqlite import SQLiteDialect_pysqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.framework.db.threaded import ThreadedConnection, ThreadedDialect


class ThreadedSqliteDialect(ThreadedDialect, SQLiteDialect_pysqlite):
    driver_module = "sqlite3"
    supports_statement_cache = True

    def on_connect(self) -> None:  # type: ignore[override]
        """不登记 pysqlite 的正则函数，它会绕过工作线程直接调用驱动连接。"""


registry.register("sqlite.yudao_threaded", __name__, "ThreadedSqliteDialect")


@pytest.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(
        f"sqlite+yudao_threaded:///{tmp_path / 'demo.db'}",
        connect_args={"check_same_thread": True},
        pool_size=1,
        max_overflow=0,
        pool_timeout=5,
    )
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE demo (id INTEGER PRIMARY KEY)"))
    yield engine
    await engine.dispose()


async def _ids(engine: AsyncEngine) -> list[int]:
    async with engine.connect() as conn:
        return list((await conn.execute(text("SELECT id FROM demo ORDER BY id"))).scalars())


async def test_commit_rollback_and_driver_error(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        assert (await conn.execute(text("INSERT INTO demo VALUES (:id)"), [{"id": 1}, {"id": 2}])).rowcount == 2
    async with engine.connect() as conn:
        await conn.execute(text("INSERT INTO demo VALUES (3)"))
        await conn.rollback()
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(text("INSERT INTO demo VALUES (4)"))
            await conn.execute(text("INSERT INTO demo VALUES (1)"))
    assert await _ids(engine) == [1, 2]


async def test_cancelled_statement_discards_connection(engine: AsyncEngine) -> None:
    """取消不等仍在执行的语句；这条连接不回连接池，语句结束后关闭，未提交的写入回滚。"""
    started, release = threading.Event(), threading.Event()
    used: list[ThreadedConnection] = []

    def pause() -> int:
        started.set()
        release.wait(10)
        return 8

    async def write() -> None:
        async with engine.begin() as conn:
            driver: Any = (await conn.get_raw_connection()).driver_connection
            used.append(driver)
            await driver.run(driver.raw.create_function, "pause", 0, pause)
            await conn.execute(text("INSERT INTO demo VALUES (7)"))
            await conn.execute(text("INSERT INTO demo VALUES (pause())"))

    task = asyncio.create_task(write())
    try:
        assert await asyncio.to_thread(started.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not used[0].terminate().done()
        async with engine.connect() as conn:
            assert (await conn.get_raw_connection()).driver_connection is not used[0]
            assert (await conn.execute(text("SELECT COUNT(*) FROM demo"))).scalar_one() == 0
    finally:
        release.set()
    await asyncio.wrap_future(used[0].terminate())
    async with engine.begin() as conn:
        await conn.execute(text("INSERT INTO demo VALUES (9)"))
    assert await _ids(engine) == [9]


async def test_cancelled_connect_closes_connection() -> None:
    started, release, closed = threading.Event(), threading.Event(), threading.Event()

    class Raw:
        def close(self) -> None:
            closed.set()

    def connect() -> Raw:
        started.set()
        release.wait(10)
        return Raw()

    task = asyncio.create_task(ThreadedConnection.connect(connect))
    try:
        assert await asyncio.to_thread(started.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not closed.is_set()
    finally:
        release.set()
    assert await asyncio.to_thread(closed.wait, 10)
