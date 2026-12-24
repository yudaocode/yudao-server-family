"""连接池与会话工厂、提交后回调与数据库命名锁。

SQLAlchemy 只当查询构造用：Core 的 `Table`、`select()`、显式列出列的 `insert()` / `update()`；不用 ORM 映射、
不用 Alembic，不注册改写查询的事件钩子。repository 函数通过参数接收 `AsyncSession`，自己不开启也不提交事务。
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

from sqlalchemy import URL, Integer, outparam, text
from sqlalchemy.dialects import registry
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.framework.db.db_type import MYSQL, ORACLE, POSTGRESQL, SQLSERVER
from app.framework.db.types import TIME_ZONE_ATTR
from app.framework.db.url import parse_database_url, parse_mysql_url

logger = logging.getLogger(__name__)

DEFAULT_MAX_OPEN_CONNS = 20


class TooManyResultsError(RuntimeError):
    """按唯一语义查询却查到多行（MyBatis TooManyResultsException），按系统异常处理。"""


class NamedLockBusyError(RuntimeError):
    """`Database.locked_transaction` 的命名锁正被别的连接持有。"""


@dataclass(frozen=True, slots=True)
class LockRow:
    """OceanBase 上与命名锁一起使用的占位行所在的表，与它没有默认值的非空列（除 id 外）。"""

    table: str
    columns: tuple[str, ...]


# MySQL 的命名锁按服务器实例共享、不分库：锁名在服务端拼上当前库名再取 SHA-1（`yudao:<命名空间>:<SHA-1(库名:键)>`），
# 共用一台 MySQL 的不同应用库互不影响，本库同一个键仍互斥。写法与 PHP、Node.js 的短信签发锁相同
MYSQL_LOCK_NAME_SQL = "CONCAT('yudao:', :namespace, ':', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', :key)))"
# Oracle 的 DBMS_LOCK 按实例共享：锁号由服务端取「当前模式:锁名」的哈希（0–2^30-1，DBMS_LOCK 允许的用户锁号范围），
# 不等待，提交或回滚时释放。需要库管理员执行 GRANT EXECUTE ON DBMS_LOCK TO <应用用户>
ORACLE_LOCK_SQL = (
    "BEGIN :status := DBMS_LOCK.REQUEST(DBMS_UTILITY.GET_HASH_VALUE("
    "SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA') || ':' || :key, 0, 1073741824), DBMS_LOCK.X_MODE, 0, TRUE); END;"
)
# SQL Server 的应用锁按库区分，随事务释放。驱动用隐式事务，EXEC 不会开启事务，先读一次系统表让事务开始；NOCOUNT 让
# 最后的 SELECT 成为唯一的结果，用完还原，不影响同一连接之后的行数
SQL_SERVER_LOCK_SQL = (
    "SET NOCOUNT ON; DECLARE @status int; SELECT @status = MAX(schema_id) FROM sys.schemas; "
    "EXEC @status = sp_getapplock @Resource = :key, @LockMode = 'Exclusive', @LockOwner = 'Transaction', "
    "@LockTimeout = 0; SET NOCOUNT OFF; SELECT @status"
)
# GET_LOCK 的名称最长 64 个字符：'yudao:' 6 个、':' 1 个、SHA-1 40 个，命名空间最长 17 个
_MAX_LOCK_NAMESPACE = 17
MYSQL_LOCK_WAIT_TIMEOUT = 1205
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


_DIALECTS = "app.framework.db.dialects"
registry.register("postgresql.yudao_asyncpg", _DIALECTS, "YudaoPostgresDialect")
registry.register("oracle.yudao_oracledb", _DIALECTS, "YudaoOracleDialect")
registry.register("mssql.yudao_mssqlpython", _DIALECTS, "YudaoSqlServerDialect")


async def _try_transaction_lock(conn: AsyncConnection, kind: str, name: str) -> bool:
    """在 PostgreSQL、Oracle、SQL Server 的当前事务里取命名锁（不等待），事务结束时由数据库释放。"""
    if kind == POSTGRESQL:
        key = _advisory_lock_key(name)
        return bool((await conn.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key})).scalar_one())
    if kind == SQLSERVER:
        status = int((await conn.execute(text(SQL_SERVER_LOCK_SQL), {"key": name})).scalar_one())
        if status < -1:
            raise RuntimeError(f"sp_getapplock 返回 {status}")
        return status >= 0
    result: Any = await conn.execute(text(ORACLE_LOCK_SQL).bindparams(outparam("status", Integer())), {"key": name})
    status = int(result.out_parameters["status"])
    if status not in (0, 1):
        raise RuntimeError(f"DBMS_LOCK.REQUEST 返回 {status}")
    return status == 0


async def _lock_row(conn: AsyncConnection, row: LockRow, name: str) -> None:
    """在当前事务里占用由 name 算出的负数主键：插入后马上删除，行锁保留到事务结束，不留行。同名的另一个事务在插入时
    等待，超过数据库的锁等待时间按锁忙。不同名字算出同一主键时只会多等。只用于 OceanBase：InnoDB 上三个事务这样
    争同一主键会死锁。"""
    row_id = -int(hashlib.sha1(name.encode()).hexdigest()[:13], 16) - 1
    names = ", ".join(("id", *row.columns))
    values = ", ".join((":id", *("'0'" for _ in row.columns)))
    try:
        await conn.execute(text(f"INSERT INTO {row.table} ({names}) VALUES ({values})"), {"id": row_id})
    except DBAPIError as error:
        if error.orig is not None and error.orig.args[:1] == (MYSQL_LOCK_WAIT_TIMEOUT,):
            raise NamedLockBusyError(row.table) from error
        raise
    await conn.execute(text(f"DELETE FROM {row.table} WHERE id = :id"), {"id": row_id})


class Database:
    """连接池与会话工厂。`session()` 开启会话；需要事务时由最外层 service 用 `async with session.begin()`。"""

    def __init__(self, engine: AsyncEngine, time_zone: tzinfo) -> None:
        setattr(engine.sync_engine.dialect, TIME_ZONE_ATTR, time_zone)
        self.engine = engine
        self.time_zone = time_zone
        self._sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        self._oceanbase: bool | None = None  # 首次取命名锁时按 VERSION() 判定

    @classmethod
    def connect(cls, raw_url: str, time_zone: tzinfo, max_open: int = DEFAULT_MAX_OPEN_CONNS) -> Database:
        """按协议连接 MySQL（asyncmy）、PostgreSQL（asyncpg）、Oracle（python-oracledb 的 thin 模式）或 SQL Server
        （mssql-python）。"""
        parsed = parse_database_url(raw_url)
        url: str | URL
        connect_args: dict[str, Any]
        if parsed.kind == MYSQL:
            # OceanBase 握手状态可能让 asyncmy 误以为已关闭自动提交，显式设置以保证事务可以回滚。
            url, connect_args = (
                "mysql+asyncmy://",
                {**parsed.params, "charset": "utf8mb4", "init_command": "SET autocommit=0"},
            )
        elif parsed.kind == ORACLE:
            url, connect_args = "oracle+yudao_oracledb://", parsed.params
        elif parsed.kind == SQLSERVER:
            params = dict(parsed.params)
            url = URL.create("mssql+yudao_mssqlpython", username=params.pop("user"), **params)
            connect_args = {}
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
        """数据库类型，取值见 db_type。"""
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
        self, namespace: str, key: str, *, row: LockRow, advisory_name: str | None = None
    ) -> AsyncIterator[AsyncSession]:
        """在一个 READ COMMITTED 事务里持有数据库命名锁（不等待），产出这个事务的会话，正常结束时提交、异常时回滚。

        锁由命名空间与键确定，与事务在同一条连接上，没有租期：持有者没提交前别人拿不到锁；持有者的连接断开时写入回滚、
        锁同时释放，不会出现锁已到期而旧持有者照常提交的情况。MySQL 用 `GET_LOCK(锁名, 0)`，锁名带当前库名
        （`MYSQL_LOCK_NAME_SQL`），提交或回滚之后才 `RELEASE_LOCK`，释放失败或中途被取消时作废这条连接，不把仍持锁的
        连接还回连接池；PostgreSQL 用 `pg_try_advisory_xact_lock`（咨询锁本身按库区分），键取 `advisory_name`（默认
        `命名空间:键`）的哈希，事务结束时自动释放；沿用旧版本的咨询锁名称时传入 `advisory_name`，新旧版本交叉运行时仍
        互斥；Oracle 用随事务释放的 `DBMS_LOCK`（`ORACLE_LOCK_SQL`），SQL Server 用随事务释放的 `sp_getapplock`
        （`SQL_SERVER_LOCK_SQL`），名称同 PostgreSQL。OceanBase 首次并发 `GET_LOCK` 同一名字时各会话可能各分配一个
        锁编号、都返回成功（4.4.2 的 ObGetLockExecutor 先查后写），所以取到锁后再占用 row 表里的占位行（`_lock_row`），
        只有这种情况会等待上一个持有者结束，平时仍由 `GET_LOCK` 立即拒绝。事务固定
        READ COMMITTED：拿到锁之后的查询能看到上一个持有者已提交的写入（MySQL 默认的 REPEATABLE READ、部署把 PostgreSQL
        默认级别调高时，快照可能早于上一个持有者的提交）。拿不到锁时抛 NamedLockBusyError；`after_commit` 登记的回调在
        确认提交后立即调用。"""
        if not 0 < len(namespace) <= _MAX_LOCK_NAMESPACE:
            raise ValueError(f"命名锁的命名空间须为 1–{_MAX_LOCK_NAMESPACE} 个字符")
        async with self.engine.connect() as conn:
            await conn.execution_options(isolation_level="READ COMMITTED")
            if self.kind != MYSQL:
                async with conn.begin():
                    if not await _try_transaction_lock(conn, self.kind, advisory_name or f"{namespace}:{key}"):
                        raise NamedLockBusyError(namespace)
                    async with self._sessions(bind=conn) as session:
                        yield session
                _run_after_commit(session)
                return
            oceanbase = await self._is_oceanbase(conn)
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
                async with conn.begin():
                    if oceanbase:
                        await _lock_row(conn, row, f"{namespace}:{key}")
                    async with self._sessions(bind=conn) as session:
                        yield session
                _run_after_commit(session)
            finally:
                await self._release_mysql_lock(conn, lock)

    async def _is_oceanbase(self, conn: AsyncConnection) -> bool:
        if self._oceanbase is None:
            version = str((await conn.execute(text("SELECT VERSION()"))).scalar_one())
            await conn.commit()
            self._oceanbase = "OceanBase" in version
        return self._oceanbase

    @staticmethod
    async def _release_mysql_lock(conn: AsyncConnection, lock: Mapping[str, str]) -> None:
        """事务提交或回滚之后释放 MySQL 命名锁。释放失败不覆盖业务结果，作废连接让锁随连接关闭释放；被取消时同样作废
        连接再继续取消。没有返回 1 也算失败：OceanBase 上几个会话都取到同名锁时，按名字可能释放不到自己的那一把。"""
        try:
            released = (await conn.execute(text(f"SELECT RELEASE_LOCK({MYSQL_LOCK_NAME_SQL})"), lock)).scalar_one()
            await conn.commit()
            if released != 1:
                raise RuntimeError(f"RELEASE_LOCK 返回 {released}")
        except Exception as error:
            logger.warning("释放数据库命名锁失败，作废该连接", extra={"error": type(error).__name__})
            await conn.invalidate()
        except BaseException:
            await conn.invalidate()
            raise

    async def dispose(self) -> None:
        await self.engine.dispose()
