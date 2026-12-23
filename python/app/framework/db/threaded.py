"""同步 DBAPI 驱动的 asyncio 适配：SQL Server（mssql-python）等只有同步驱动的数据库经这里接入 SQLAlchemy asyncio。

每条连接配一个工作线程，这条连接的全部驱动调用都按提交顺序在该线程执行：驱动不会被两个线程同时使用，请求取消后仍在
执行的语句也不会和随后的关闭并发。取消只结束等待，已开始的语句会执行完，连接由 SQLAlchemy 作废、排在它之后关闭，未提交
的写入随关闭回滚。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from importlib import import_module
from typing import Any

from sqlalchemy import URL, Pool
from sqlalchemy.connectors.asyncio import AsyncAdapt_dbapi_connection, AsyncAdapt_dbapi_module
from sqlalchemy.pool import AsyncAdaptedQueuePool
from sqlalchemy.util.concurrency import await_


def _close_connected(future: Future[Any]) -> None:
    """建连等待被取消后，在同一线程关闭已经建好的连接；建连本身失败时没有连接可关。"""
    if not future.cancelled() and future.exception() is None:
        future.result().close()


class ThreadedCursor:
    """SQLAlchemy 适配层要求的 asyncio 游标，驱动调用都交给所属连接的工作线程。"""

    def __init__(self, connection: ThreadedConnection) -> None:
        self._connection = connection
        self.raw: Any = None

    async def __aenter__(self) -> ThreadedCursor:
        self.raw = await self._connection.run(self._connection.raw.cursor)
        return self

    @property
    def description(self) -> Any:
        return self.raw.description

    @property
    def rowcount(self) -> int:
        return int(self.raw.rowcount)

    @property
    def lastrowid(self) -> Any:
        return self.raw.lastrowid

    async def execute(self, operation: Any, parameters: Any = None) -> None:
        args = (operation,) if parameters is None else (operation, parameters)
        await self._connection.run(self.raw.execute, *args)

    async def executemany(self, operation: Any, parameters: Any) -> None:
        await self._connection.run(self.raw.executemany, operation, parameters)

    async def fetchall(self) -> Sequence[Any]:
        rows: Sequence[Any] = await self._connection.run(self.raw.fetchall)
        return rows

    async def nextset(self) -> bool | None:
        more: bool | None = await self._connection.run(self.raw.nextset)
        return more

    async def close(self) -> None:
        await self._connection.run(self.raw.close)


class ThreadedConnection:
    """一条同步驱动连接和它的工作线程。"""

    def __init__(self, worker: ThreadPoolExecutor, raw: Any) -> None:
        self._worker = worker
        self._closing: Future[Any] | None = None
        self.raw = raw

    @classmethod
    async def connect(cls, connect: Callable[..., Any], *args: Any, **kwargs: Any) -> ThreadedConnection:
        worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="database")
        future = worker.submit(connect, *args, **kwargs)
        try:
            return cls(worker, await asyncio.wrap_future(future))
        except BaseException:
            worker.submit(_close_connected, future)
            worker.shutdown(wait=False)
            raise

    async def run(self, function: Callable[..., Any], *args: Any) -> Any:
        return await asyncio.wrap_future(self._worker.submit(function, *args))

    def cursor(self) -> ThreadedCursor:
        return ThreadedCursor(self)

    async def commit(self) -> None:
        await self.run(self.raw.commit)

    async def rollback(self) -> None:
        await self.run(self.raw.rollback)

    def terminate(self) -> Future[Any]:
        """登记关闭并停止接收新调用，不等待：排在它前面的语句执行完后关闭。"""
        if self._closing is None:
            self._closing = self._worker.submit(self.raw.close)
            self._worker.shutdown(wait=False)
        return self._closing

    async def close(self) -> None:
        # shield：等待被取消时不撤销已登记的关闭，避免连接泄漏
        await asyncio.shield(asyncio.wrap_future(self.terminate()))


class AsyncAdaptThreadedConnection(AsyncAdapt_dbapi_connection):
    __slots__ = ()

    _connection: ThreadedConnection  # type: ignore[assignment]

    @property
    def autocommit(self) -> bool:
        return bool(await_(self._connection.run(getattr, self._connection.raw, "autocommit")))

    @autocommit.setter
    def autocommit(self, value: bool) -> None:
        await_(self._connection.run(setattr, self._connection.raw, "autocommit", value))

    def terminate(self) -> None:
        self._connection.terminate()


class ThreadedDBAPI(AsyncAdapt_dbapi_module):
    """驱动模块的适配：只换掉 connect，异常类、paramstyle 等取驱动模块的同名属性。"""

    def __getattr__(self, name: str) -> Any:
        return getattr(self.driver, name)

    def connect(self, *args: Any, **kwargs: Any) -> AsyncAdaptThreadedConnection:
        connection: Any = ThreadedConnection.connect(self.driver.connect, *args, **kwargs)
        return await_(AsyncAdaptThreadedConnection.create(self, connection))


class ThreadedDialect:
    """放在 SQLAlchemy 同步方言之前继承，使它可用于 create_async_engine；driver_module 是驱动的模块名。"""

    driver_module: str
    is_async = True
    has_terminate = True

    @classmethod
    def import_dbapi(cls) -> Any:
        return ThreadedDBAPI(import_module(cls.driver_module))

    @classmethod
    def get_pool_class(cls, url: URL) -> type[Pool]:
        return AsyncAdaptedQueuePool

    def get_driver_connection(self, connection: Any) -> Any:
        return connection._connection

    def do_terminate(self, dbapi_connection: Any) -> None:
        dbapi_connection.terminate()
