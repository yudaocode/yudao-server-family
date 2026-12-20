"""与业务表无关的数据库辅助：连接、bit(1) 与时区列类型、逻辑删除的统一入口和启动时的只读结构检查。

SQLAlchemy 只当查询构造用：Core 的 `Table`、`select()`、显式列出列的 `insert()` / `update()`；不用 ORM 映射、
不用 Alembic，不注册改写查询的事件钩子。repository 函数通过参数接收 `AsyncSession`，自己不开启也不提交事务。
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import math
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any, cast
from urllib.parse import parse_qsl, unquote, urlsplit

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    CursorResult,
    Double,
    Insert,
    RowMapping,
    Select,
    SmallInteger,
    Table,
    TypeDecorator,
    Update,
    func,
    text,
    true,
    update,
)
from sqlalchemy.dialects.mysql import BIT
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.compiler import SQLCompiler
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.operators import OperatorClass
from sqlalchemy.types import DateTime, TypeEngine

from app.framework.common.pojo import PAGE_SIZE_NONE, PageParam, PageParamNullError, PageResult
from app.framework.common.util.number import float32_text, round_float32
from app.framework.common.util.text import has_text

logger = logging.getLogger(__name__)

DEFAULT_MAX_OPEN_CONNS = 20
_TIME_ZONE_ATTR = "yudao_time_zone"


class TooManyResultsError(RuntimeError):
    """按唯一语义查询却查到多行（MyBatis TooManyResultsException），按系统异常处理。"""


class SchemaCheckError(RuntimeError):
    """启动检查发现缺表或缺列。信息只含表名、列名，可以写进启动日志。"""


class NamedLockBusyError(RuntimeError):
    """`Database.locked_transaction` 的命名锁正被别的连接持有。"""


class DatabaseUrlError(ValueError):
    """连接串格式错误。错误信息只写固定格式说明，不回显原地址（避免把密码写进日志）。"""


MYSQL = "mysql"
POSTGRESQL = "postgresql"
_URL_FORMAT = "数据库地址格式应为 mysql://用户:密码@主机:端口/库名 或 postgres://用户:密码@主机:端口/库名"
# PostgreSQL 连接串接受的参数（同 libpq 写法）；sslmode 原样交给 asyncpg
_PG_SSL_MODES = ("disable", "allow", "prefer", "require", "verify-ca", "verify-full")


@dataclass(frozen=True)
class DatabaseUrl:
    """`YUDAO_DATABASE_URL` 解析结果：kind 为 mysql 或 postgresql，params 是驱动（asyncmy、asyncpg）的连接参数。"""

    kind: str
    params: dict[str, Any]


def parse_database_url(raw_url: str) -> DatabaseUrl:
    """解析 `mysql://用户:密码@主机:端口/库名`（查询参数不使用）或 `postgres://`（`postgresql://`）
    `用户:密码@主机:端口/库名[?sslmode=…&application_name=…]`。"""
    try:
        parts = urlsplit(raw_url)
        port = parts.port
    except ValueError as error:
        raise DatabaseUrlError(_URL_FORMAT) from error
    if parts.scheme not in ("mysql", "postgres", "postgresql") or not parts.hostname:
        raise DatabaseUrlError(_URL_FORMAT)
    database = parts.path.lstrip("/")
    if not database:
        raise DatabaseUrlError("数据库地址缺少库名")
    params: dict[str, Any] = {
        "host": parts.hostname,
        "user": unquote(parts.username or ""),
        "password": unquote(parts.password or ""),
        "database": unquote(database),
    }
    if parts.scheme == "mysql":
        # MySQL 保留既有行为：未写端口与显式 0 都取 3306
        return DatabaseUrl(MYSQL, {**params, "port": port or 3306})
    if port == 0:
        # 只有未写端口才取默认 5432；显式 0 是配置错误，不改连默认端口上的另一个实例
        raise DatabaseUrlError("PostgreSQL 地址的端口不能为 0")
    params["port"] = 5432 if port is None else port
    try:
        query = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=bool(parts.query))
    except ValueError as error:
        raise DatabaseUrlError(_URL_FORMAT) from error
    for key, value in query:
        if key == "sslmode" and value in _PG_SSL_MODES:
            params["ssl"] = value
        elif key == "application_name":
            params["server_settings"] = {"application_name": value}
        else:
            raise DatabaseUrlError("PostgreSQL 地址只支持 sslmode、application_name 参数")
    return DatabaseUrl(POSTGRESQL, params)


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


def parse_mysql_url(raw_url: str) -> dict[str, Any]:
    """解析 `mysql://用户:密码@主机:端口/库名`，返回 asyncmy 的连接参数。"""
    parsed = parse_database_url(raw_url)
    if parsed.kind != MYSQL:
        raise DatabaseUrlError("数据库地址格式应为 mysql://用户:密码@主机:端口/库名")
    return parsed.params


class Bit(TypeDecorator[bool]):
    """MySQL bit(1) 与 PostgreSQL bool：MySQL 驱动读出 b'\\x00' / b'\\x01'，写入用整数 0/1；PostgreSQL 读写布尔。"""

    impl = BIT(1)
    cache_ok = True
    operator_classes = OperatorClass.BOOLEAN

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == POSTGRESQL:
            return dialect.type_descriptor(Boolean())
        return dialect.type_descriptor(BIT(1))

    def process_bind_param(self, value: bool | int | None, dialect: Dialect) -> bool | int | None:
        if value is None:
            return None
        if dialect.name == POSTGRESQL:
            return bool(value)
        return 1 if value else 0

    def process_result_value(self, value: Any, dialect: Dialect) -> bool | None:
        if value is None:
            return None
        if isinstance(value, bytes | bytearray):
            return any(value)
        return bool(value)


class Deleted(Bit):
    """逻辑删除列 `deleted`：MySQL bit(1)，PostgreSQL int2（yudao 的 PostgreSQL 脚本），条件与写入都用 0/1。"""

    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == POSTGRESQL:
            return dialect.type_descriptor(SmallInteger())
        return dialect.type_descriptor(BIT(1))

    def process_bind_param(self, value: bool | int | None, dialect: Dialect) -> bool | int | None:
        if value is None:
            return None
        return 1 if value else 0


class JavaDouble(TypeDecorator[float]):
    """生成代码的 Double 字段（MySQL double、PostgreSQL double precision）：读写 float。

    MySQL 不能存 Infinity、NaN：Connector/J 9.7.0 的 setDouble 在发送前报 S1009（固定 Java 经真实 HTTP 与 JDBC
    实测，见 python/AGENTS.md 第 13 节），这里同样在执行前报错（系统异常，不写库）；PostgreSQL 照存（pgjdbc 同样
    写入 Infinity）。不经 Decimal：asyncmy 把 Decimal 写成定点数字，MySQL 按最多 65 位的 DECIMAL 字面量截断，
    1.8e308、1e100 会被静默写成 1e65。"""

    impl = Double
    cache_ok = True

    def process_bind_param(self, value: float | None, dialect: Dialect) -> float | None:
        if value is None:
            return None
        value = float(value)
        if dialect.name != POSTGRESQL and not math.isfinite(value):
            raise ValueError(f"'{_java_double_text(value)}' is not a valid numeric or approximate numeric value")
        return value

    def process_result_value(self, value: Any, dialect: Dialect) -> float | None:
        return None if value is None else float(value)


class JavaFloat(JavaDouble):
    """生成代码的 Float 字段（MySQL float、PostgreSQL real）：值已是单精度（请求绑定时舍入）。写入时 PostgreSQL 传
    该单精度值本身（pgjdbc 的 setFloat 传 float4），MySQL 传它最短的十进制写法（Connector/J 按文本发送，同
    `Float#toString` 的数字）；不是有限数时同 JavaDouble。读出按单精度取最短写法（Java DO 的 Float 经
    `Float#toString` 输出）。"""

    cache_ok = True

    def process_bind_param(self, value: float | None, dialect: Dialect) -> float | None:
        value = super().process_bind_param(value, dialect)
        if value is None or dialect.name == POSTGRESQL or not math.isfinite(value):
            return value
        return float(float32_text(value))

    def process_result_value(self, value: Any, dialect: Dialect) -> float | None:
        if value is None:
            return None
        number = float(value)
        if not math.isfinite(number):
            return number
        return float(float32_text(round_float32(repr(number))))


def _java_double_text(value: float) -> str:
    if math.isnan(value):
        return "NaN"
    return "Infinity" if value > 0 else "-Infinity"


class NumericId(TypeDecorator[int]):
    """主键在 yudao 的 PostgreSQL 脚本里是 numeric(20,0)（MySQL `bigint unsigned`，如 system_social_user、
    system_social_user_bind）：asyncpg 读出 Decimal，这里统一转回 int，与其它 bigint 主键一致。"""

    impl = BigInteger
    cache_ok = True

    def process_result_value(self, value: Any, dialect: Dialect) -> int | None:
        return None if value is None else int(value)


class LocalDateTime(TypeDecorator[datetime]):
    """MySQL datetime（无时区）按显式配置的时区读写：读出带时区的 datetime，写入前换算到该时区再去掉时区。

    时区挂在 Engine 的方言上（`Database` 构造时设置），与 Java 服务端时区一致。
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("写入 datetime 列的值必须带时区")
        return value.astimezone(_time_zone(dialect)).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=_time_zone(dialect))


def _time_zone(dialect: Dialect) -> tzinfo:
    zone: tzinfo | None = getattr(dialect, _TIME_ZONE_ATTR, None)
    if zone is None:
        raise RuntimeError("数据库方言没有配置时区，请通过 Database 创建连接")
    return zone


class Database:
    """连接池与会话工厂。`session()` 开启会话；需要事务时由最外层 service 用 `async with session.begin()`。"""

    def __init__(self, engine: AsyncEngine, time_zone: tzinfo) -> None:
        setattr(engine.sync_engine.dialect, _TIME_ZONE_ATTR, time_zone)
        self.engine = engine
        self.time_zone = time_zone
        self._sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    @classmethod
    def connect(cls, raw_url: str, time_zone: tzinfo, max_open: int = DEFAULT_MAX_OPEN_CONNS) -> Database:
        """按协议连接 MySQL（asyncmy）或 PostgreSQL（asyncpg）。"""
        parsed = parse_database_url(raw_url)
        if parsed.kind == MYSQL:
            url, connect_args = "mysql+asyncmy://", {**parsed.params, "charset": "utf8mb4"}
        else:
            url, connect_args = "postgresql+asyncpg://", parsed.params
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


def not_deleted(table: Table) -> ColumnElement[bool]:
    """逻辑删除条件 `表.deleted = 0`。"""
    condition: ColumnElement[bool] = table.c.deleted == 0
    return condition


def mark_deleted(table: Table, *conditions: ColumnElement[bool]) -> Update:
    """逻辑删除：只改 deleted 列、只改未删除的行（与 MyBatis-Plus 逻辑删除生成的 UPDATE 一致）。"""
    return update(table).where(not_deleted(table), *conditions).values(deleted=1)


def mark_deleted_by(table: Table, now: datetime, operator: int | None, *conditions: ColumnElement[bool]) -> Update:
    """逻辑删除并按 DefaultDBFieldHandler#updateFill 补 update_time 与 updater：实体继承 BaseDO 时，MyBatis-Plus
    3.5.18 的 deleteById、deleteByIds 生成 `SET updater=?, update_time=?, deleted=1 ... AND deleted=0`。"""
    return mark_deleted(table, *conditions).values(**audit_values(now, operator, insert=False))


def like_if_present(column: Any, value: str | None) -> ColumnElement[bool]:
    """likeIfPresent：值有文字（StringUtils.hasText）时 `column LIKE '%值%'`，值原样（不转义 % 与 _）。"""
    if value is None or not has_text(value):
        return true()
    condition: ColumnElement[bool] = column.like("%" + value + "%")
    return condition


def eq_if_present(column: Any, value: object) -> ColumnElement[bool]:
    """eqIfPresent：值非 null（字符串还要非空串，ObjectUtil.isNotEmpty）时 `column = 值`。"""
    if value is None or value == "":
        return true()
    condition: ColumnElement[bool] = column == value
    return condition


def between_if_present(column: Any, start: object, end: object) -> ColumnElement[bool]:
    """betweenIfPresent：两端都有时 BETWEEN，只有一端时 >= 或 <=（日期时间、日期、时间的区间都用它）。"""
    if start is not None and end is not None:
        condition: ColumnElement[bool] = column.between(start, end)
        return condition
    if start is not None:
        return column >= start  # type: ignore[no-any-return]
    if end is not None:
        return column <= end  # type: ignore[no-any-return]
    return true()


def audit_values(now: datetime, operator: int | None, *, insert: bool) -> dict[str, Any]:
    """DefaultDBFieldHandler：写入 create_time/update_time；有登录用户时写 creator/updater（匿名时取列默认值）。"""
    values: dict[str, Any] = {"update_time": now}
    if insert:
        values["create_time"] = now
    if operator is not None:
        values["updater"] = str(operator)
        if insert:
            values["creator"] = str(operator)
    return values


def auto_id(value: int | None) -> dict[str, Any]:
    """创建接口请求体里的 id 对应 MyBatis-Plus IdType.AUTO（yudao `id-type: NONE` 在 MySQL 上适配为 AUTO）的写法：
    实体经 BeanUtils 同名映射带上 id，正数时 INSERT 照写该列（主键冲突按系统异常）；null、0 由数据库自增（Java 写入
    0 时 MySQL 默认 sql_mode 同样自增）。负数与 Go 参照 `db.AutoID` 一致保守地按自增处理（Java 的回填结果未实证）。"""
    return {"id": value} if value is not None and value > 0 else {}


async def first_mapping(session: AsyncSession, stmt: Select[Any]) -> RowMapping | None:
    """执行查询，取第一行（没有时为 None）。"""
    row: RowMapping | None = (await session.execute(stmt)).mappings().first()
    return row


async def one_mapping(session: AsyncSession, stmt: Select[Any]) -> RowMapping | None:
    """MyBatis-Plus BaseMapper#selectOne（3.5.18）：查出全部匹配行，多于一行抛 TooManyResultsError（Java
    TooManyResultsException，按系统异常返回），否则返回唯一的一行或 None。"""
    rows = list((await session.execute(stmt)).mappings())
    if len(rows) > 1:
        raise TooManyResultsError(
            f"Expected one result (or null) to be returned by selectOne(), but found: {len(rows)}"
        )
    return rows[0] if rows else None


async def paginate(
    session: AsyncSession, stmt: Select[Any], order_by: Sequence[Any], page: PageParam
) -> PageResult[RowMapping]:
    """MyBatis-Plus 分页插件 + BaseMapperX#selectPage：先 COUNT，为 0 时不查列表；PAGE_SIZE_NONE 时查全部、总数取
    列表长度。pageNo 小于 1 时偏移按 0，pageSize 为 0 时列表为空。只有不做 @Valid 的接口会遇到：pageSize 为 null，
    或不是 PAGE_SIZE_NONE 时 pageNo 为 null，按系统异常；pageSize 为其它负数时分页插件不统计总数、不加 LIMIT，查全部、
    总数为 0。"""
    if page.page_size == PAGE_SIZE_NONE and not page.size_null:
        rows = list((await session.execute(stmt.order_by(*order_by))).mappings())
        return PageResult(rows, len(rows))
    if page.size_null or page.no_null:
        raise PageParamNullError("分页参数为 null（MyBatisUtils#buildPage 拆箱 NPE）")
    if page.page_size < 0:
        return PageResult(list((await session.execute(stmt.order_by(*order_by))).mappings()), 0)
    count_stmt = stmt.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    total = int((await session.execute(count_stmt)).scalar_one())
    if total == 0 or page.page_size == 0:
        return PageResult([], total)
    offset = (page.page_no - 1) * page.page_size if page.page_no > 0 else 0
    rows = list((await session.execute(stmt.order_by(*order_by).offset(offset).limit(page.page_size))).mappings())
    return PageResult(rows, total)


# 实体的 `@KeySequence` 不是「<表名>_seq」的表。Java 9be291b 只有 OAuth2RefreshTokenDO：与 OAuth2AccessTokenDO 共用
# system_oauth2_access_token_seq，system_oauth2_refresh_token_seq 不被 Java 使用（同 Go 参照 db.sequenceOverrides）
SEQUENCE_OVERRIDES = {"system_oauth2_refresh_token": "system_oauth2_access_token_seq"}


def sequence_name(table: str) -> str:
    """PostgreSQL 上表的主键序列：`SEQUENCE_OVERRIDES` 登记的取登记值，其余为 `<表名>_seq`。"""
    return SEQUENCE_OVERRIDES.get(table, table + "_seq")


async def insert_returning_id(session: AsyncSession, stmt: Insert, *, pk: str = "id") -> int:
    """执行插入，返回主键。MySQL 取 OK 包的 insert id（显式写入非 0 主键时就是该值；写 0 时照常自增，与 MyBatis
    useGeneratedKeys 回填一致）。PostgreSQL 的表没有默认值：先取 `sequence_name(表名)` 的 nextval 写入主键列再插入，
    对应 Java 在 PostgreSQL 上的 `IdType.INPUT` + `@KeySequence`（SelectKeyGenerator 插入前无条件覆盖主键，请求里带的
    主键不生效）。主键列默认为 `id`，代码生成的表按 @TableId 所在的列传 pk。所有插入都经这里。"""
    if session.get_bind().dialect.name == POSTGRESQL:
        table = cast(Table, stmt.table)
        next_id = int((await session.execute(text(f"SELECT nextval('{sequence_name(table.name)}')"))).scalar_one())
        await session.execute(stmt.values({pk: next_id}))
        return next_id
    result = cast(CursorResult[Any], await session.execute(stmt))
    if result.lastrowid:
        return int(result.lastrowid)
    key = result.inserted_primary_key
    if key is None:
        raise RuntimeError("插入后没有取到主键")
    return int(key[0])


class find_in_set(FunctionElement[bool]):
    """yudao SqlDialectUtils 的 FIND_IN_SET：值在逗号分隔的列里。MySQL `FIND_IN_SET(?, 列) > 0`，PostgreSQL
    `POSITION(',' || CAST(? AS VARCHAR) || ',' IN ',' || 列 || ',') > 0`（同 Go 参照 `db.FindInSet`）。"""

    type = Boolean()
    inherit_cache = True
    name = "find_in_set"


@compiles(find_in_set, MYSQL)
def _find_in_set_mysql(element: find_in_set, compiler: SQLCompiler, **kw: Any) -> str:
    value, column = list(element.clauses)
    return f"FIND_IN_SET({compiler.process(value, **kw)}, {compiler.process(column, **kw)}) > 0"


@compiles(find_in_set, POSTGRESQL)
def _find_in_set_postgresql(element: find_in_set, compiler: SQLCompiler, **kw: Any) -> str:
    value, column = list(element.clauses)
    return (
        f"POSITION(',' || CAST({compiler.process(value, **kw)} AS VARCHAR) || ',' IN ',' || "
        f"{compiler.process(column, **kw)} || ',') > 0"
    )


def columns(table: Table, names: Sequence[str]) -> list[Column[Any]]:
    return [table.c[name] for name in names]


async def check_columns(session: AsyncSession, required: Mapping[str, Sequence[str]]) -> None:
    """启动时只读检查所需的表和列，缺失时抛出 SchemaCheckError（应用不建表、不改表）。"""
    schema = "current_schema()" if session.get_bind().dialect.name == POSTGRESQL else "DATABASE()"
    result = await session.execute(
        text(f"SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = {schema}")
    )
    # 按位置解包：SQLAlchemy 2 的 Row 自带 `t` 等属性，按列别名取值会被遮住
    present = {f"{str(table).lower()}.{str(column).lower()}" for table, column in result}
    missing = sorted(
        f"{table}.{name}" for table, names in required.items() for name in names if f"{table}.{name}" not in present
    )
    if missing:
        raise SchemaCheckError("数据库缺少所需的表或列: " + ", ".join(missing))
