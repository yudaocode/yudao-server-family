"""连接池与会话工厂、提交后回调与数据库命名锁。

SQLAlchemy 只当查询构造用：Core 的 `Table`、`select()`、显式列出列的 `insert()` / `update()`；不用 ORM 映射、
不用 Alembic，不注册改写查询的事件钩子。repository 函数通过参数接收 `AsyncSession`，自己不开启也不提交事务。
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from datetime import datetime, tzinfo

from sqlalchemy import Connection, text
from sqlalchemy.dialects import registry
from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.framework.db.db_type import MYSQL, POSTGRESQL
from app.framework.db.types import TIME_ZONE_ATTR
from app.framework.db.url import parse_database_url, parse_mysql_url

logger = logging.getLogger(__name__)

DEFAULT_MAX_OPEN_CONNS = 20


class TooManyResultsError(RuntimeError):
    """按唯一语义查询却查到多行（MyBatis TooManyResultsException），按系统异常处理。"""


class NamedLockBusyError(RuntimeError):
    """`Database.locked_transaction` 的命名锁正被别的连接持有。"""


# MySQL 的命名锁按服务器实例共享、不分库：锁名在服务端拼上当前库名再取 SHA-1（`yudao:<命名空间>:<SHA-1(库名:键)>`），
# 共用一台 MySQL 的不同应用库互不影响，本库同一个键仍互斥。写法与 PHP、Node.js 的短信签发锁相同
MYSQL_LOCK_NAME_SQL = "CONCAT('yudao:', :namespace, ':', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', :key)))"
# GET_LOCK 的名称最长 64 个字符：'yudao:' 6 个、':' 1 个、SHA-1 40 个，命名空间最长 17 个
_MAX_LOCK_NAMESPACE = 17
_AFTER_COMMIT = "yudao.after_commit"


def after_commit(session: AsyncSession, callback: Callable[[], None]) -> None:
    """在 `Database.locked_transaction` 的会话里登记提交后的回调：事务确认提交后、让出事件循环之前同步调用（MySQL
    释放命名锁、归还连接这些等待都在它之后），之后请求被取消也不会漏掉。回调只做登记（如 `PostCommitTasks.start`），
    不应抛异常；回滚或提交失败时不调用。"""
    session.info.setdefault(_AFTER_COMMIT, []).append(callback)


def _run_after_commit(session: AsyncSession) -> None:
    for callback in session.info.pop(_AFTER_COMMIT, []):
        callback()


def _advisory_lock_key(name: str) -> int:
    """PostgreSQL 咨询锁的 bigint 键：名称 SHA-256 的前 8 字节（有符号）。"""
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big", signed=True)


class YudaoPostgresDialect(PGDialect_asyncpg):
    """金仓 PG 模式的 version() 返回产品版本，按 server_version_num 读取 PostgreSQL 兼容版本。"""

    supports_statement_cache = True

    def _get_server_version_info(self, connection: Connection) -> tuple[int, ...]:
        version = int(connection.exec_driver_sql("SHOW server_version_num").scalar_one())
        major, minor = divmod(version, 10000)
        return (major, minor) if major >= 10 else (major, *divmod(minor, 100))


registry.register("postgresql.yudao_asyncpg", __name__, "YudaoPostgresDialect")


class Database:
    """连接池与会话工厂。`session()` 开启会话；需要事务时由最外层 service 用 `async with session.begin()`。"""

    def __init__(self, engine: AsyncEngine, time_zone: tzinfo) -> None:
        setattr(engine.sync_engine.dialect, TIME_ZONE_ATTR, time_zone)
        self.engine = engine
        self.time_zone = time_zone
        self._sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    @classmethod
    def connect(cls, raw_url: str, time_zone: tzinfo, max_open: int = DEFAULT_MAX_OPEN_CONNS) -> Database:
        """按协议连接 MySQL（asyncmy）或 PostgreSQL（asyncpg）。"""
        parsed = parse_database_url(raw_url)
        if parsed.kind == MYSQL:
            # OceanBase 握手状态可能让 asyncmy 误以为已关闭自动提交，显式设置以保证事务可以回滚。
            url, connect_args = (
                "mysql+asyncmy://",
                {**parsed.params, "charset": "utf8mb4", "init_command": "SET autocommit=0"},
            )
        else:
            url, connect_args = "postgresql+yudao_asyncpg://", parsed.params
        engine = create_async_engine(
            url,
            connect_args=connect_args,
            pool_size=max_open,
            max_overflow=0,
            pool_recycle=1800,
            pool_pre_ping=True,
            # 错误信息不带 SQL 参数（可能含令牌、密码哈希）
            hide_parameters=True,
        )
        return cls(engine, time_zone)

    @classmethod
    def connect_mysql(cls, raw_url: str, time_zone: tzinfo, max_open: int = DEFAULT_MAX_OPEN_CONNS) -> Database:
        parse_mysql_url(raw_url)
        return cls.connect(raw_url, time_zone, max_open)

    @property
    def kind(self) -> str:
        """mysql 或 postgresql。"""
        return self.engine.dialect.name

    def now(self) -> datetime:
        """当前时间（带配置的时区）。"""
        return datetime.now(self.time_zone)

    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self._sessions() as session:
            yield session

    @contextlib.asynccontextmanager
    async def locked_transaction(
        self, namespace: str, key: str, *, advisory_name: str | None = None
    ) -> AsyncIterator[AsyncSession]:
        """在一个 READ COMMITTED 事务里持有数据库命名锁（不等待），产出这个事务的会话，正常结束时提交、异常时回滚。

        锁由命名空间与键确定，与事务在同一条连接上，没有租期：持有者没提交前别人拿不到锁；持有者的连接断开时写入回滚、
        锁同时释放，不会出现锁已到期而旧持有者照常提交的情况。MySQL 用 `GET_LOCK(锁名, 0)`，锁名带当前库名
        （`MYSQL_LOCK_NAME_SQL`），提交或回滚之后才 `RELEASE_LOCK`，释放失败或中途被取消时作废这条连接，不把仍持锁的
        连接还回连接池；PostgreSQL 用 `pg_try_advisory_xact_lock`（咨询锁本身按库区分），键取 `advisory_name`（默认
        `命名空间:键`）的哈希，事务结束时自动释放；沿用旧版本的咨询锁名称时传入 `advisory_name`，新旧版本交叉运行时仍
        互斥。事务固定
        READ COMMITTED：拿到锁之后的查询能看到上一个持有者已提交的写入（MySQL 默认的 REPEATABLE READ、部署把 PostgreSQL
        默认级别调高时，快照可能早于上一个持有者的提交）。拿不到锁时抛 NamedLockBusyError；`after_commit` 登记的回调在
        确认提交后立即调用。"""
        if not 0 < len(namespace) <= _MAX_LOCK_NAMESPACE:
            raise ValueError(f"命名锁的命名空间须为 1–{_MAX_LOCK_NAMESPACE} 个字符")
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="READ COMMITTED")
            if self.kind == POSTGRESQL:
                async with conn.begin():
                    lock_key = {"key": _advisory_lock_key(advisory_name or f"{namespace}:{key}")}
                    if not (await conn.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), lock_key)).scalar_one():
                        raise NamedLockBusyError(namespace)
                    async with self._sessions(bind=conn) as session:
                        yield session
                _run_after_commit(session)
                return
            lock = {"namespace": namespace, "key": key}
            try:
                acquired = (await conn.execute(text(f"SELECT GET_LOCK({MYSQL_LOCK_NAME_SQL}, 0)"), lock)).scalar_one()
                await conn.commit()
            except BaseException:
                # 不确定服务端是否已经给了锁：作废连接，锁随连接关闭释放
                await conn.invalidate()
                raise
            if acquired is None:
                raise RuntimeError("GET_LOCK 返回 NULL（服务端出错）")
            if acquired != 1:
                raise NamedLockBusyError(namespace)
            try:
                async with conn.begin(), self._sessions(bind=conn) as session:
                    yield session
                _run_after_commit(session)
            finally:
                await self._release_mysql_lock(conn, lock)

    @staticmethod
    async def _release_mysql_lock(conn: AsyncConnection, lock: Mapping[str, str]) -> None:
        """事务提交或回滚之后释放 MySQL 命名锁。释放失败不覆盖业务结果，作废连接让锁随连接关闭释放；被取消时同样作废
        连接再继续取消。"""
        try:
            await conn.execute(text(f"SELECT RELEASE_LOCK({MYSQL_LOCK_NAME_SQL})"), lock)
            await conn.commit()
        except Exception as error:
            logger.warning("释放数据库命名锁失败，作废该连接", extra={"error": type(error).__name__})
            await conn.invalidate()
        except BaseException:
            await conn.invalidate()
            raise

    async def dispose(self) -> None:
        await self.engine.dispose()
