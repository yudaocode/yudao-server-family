"""与业务表无关的数据库辅助：连接、bit(1) 与时区列类型、逻辑删除的统一入口和启动时的只读结构检查。

SQLAlchemy 只当查询构造用：Core 的 `Table`、`select()`、显式列出列的 `insert()` / `update()`；不用 ORM 映射、
不用 Alembic，不注册改写查询的事件钩子。repository 函数通过参数接收 `AsyncSession`，自己不开启也不提交事务。
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import datetime, tzinfo
from typing import Any, cast
from urllib.parse import unquote, urlsplit

from sqlalchemy import (
    Column,
    CursorResult,
    Insert,
    RowMapping,
    Select,
    Table,
    TypeDecorator,
    Update,
    text,
    true,
    update,
)
from sqlalchemy.dialects.mysql import BIT
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.operators import OperatorClass
from sqlalchemy.types import DateTime

from app.framework.text import has_text

DEFAULT_MAX_OPEN_CONNS = 20
_TIME_ZONE_ATTR = "yudao_time_zone"


class TooManyResultsError(RuntimeError):
    """按唯一语义查询却查到多行（MyBatis TooManyResultsException），按系统异常处理。"""


class SchemaCheckError(RuntimeError):
    """启动检查发现缺表或缺列。信息只含表名、列名，可以写进启动日志。"""


class DatabaseUrlError(ValueError):
    """连接串格式错误。错误信息只写固定格式说明，不回显原地址（避免把密码写进日志）。"""


def parse_mysql_url(raw_url: str) -> dict[str, Any]:
    """解析 `mysql://用户:密码@主机:端口/库名`，返回 asyncmy 的连接参数。"""
    try:
        parts = urlsplit(raw_url)
        port = parts.port
    except ValueError as error:
        raise DatabaseUrlError("数据库地址格式应为 mysql://用户:密码@主机:端口/库名") from error
    if parts.scheme != "mysql" or not parts.hostname:
        raise DatabaseUrlError("数据库地址格式应为 mysql://用户:密码@主机:端口/库名")
    database = parts.path.lstrip("/")
    if not database:
        raise DatabaseUrlError("数据库地址缺少库名")
    return {
        "host": parts.hostname,
        "port": port or 3306,
        "user": unquote(parts.username or ""),
        "password": unquote(parts.password or ""),
        "database": unquote(database),
    }


class Bit(TypeDecorator[bool]):
    """MySQL bit(1)：驱动读出 b'\\x00' / b'\\x01'，写入用整数 0/1。"""

    impl = BIT(1)
    cache_ok = True
    operator_classes = OperatorClass.BOOLEAN

    def process_bind_param(self, value: bool | None, dialect: Dialect) -> int | None:
        if value is None:
            return None
        return 1 if value else 0

    def process_result_value(self, value: Any, dialect: Dialect) -> bool | None:
        if value is None:
            return None
        if isinstance(value, bytes | bytearray):
            return any(value)
        return bool(value)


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
    def connect_mysql(cls, raw_url: str, time_zone: tzinfo, max_open: int = DEFAULT_MAX_OPEN_CONNS) -> Database:
        params = parse_mysql_url(raw_url)
        engine = create_async_engine(
            "mysql+asyncmy://",
            connect_args={**params, "charset": "utf8mb4"},
            pool_size=max_open,
            max_overflow=0,
            pool_recycle=1800,
            pool_pre_ping=True,
            # 错误信息不带 SQL 参数（可能含令牌、密码哈希）
            hide_parameters=True,
        )
        return cls(engine, time_zone)

    def now(self) -> datetime:
        """当前时间（带配置的时区）。"""
        return datetime.now(self.time_zone)

    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self._sessions() as session:
            yield session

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


def between_if_present(column: Any, start: datetime | None, end: datetime | None) -> ColumnElement[bool]:
    """betweenIfPresent：两端都有时 BETWEEN，只有一端时 >= 或 <=。"""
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


async def insert_returning_id(session: AsyncSession, stmt: Insert) -> int:
    """执行插入，返回自增主键：MySQL 取 OK 包的 insert id（显式写入非 0 主键时就是该值；写 0 时照常自增，
    与 MyBatis useGeneratedKeys 回填一致）。"""
    result = cast(CursorResult[Any], await session.execute(stmt))
    if result.lastrowid:
        return int(result.lastrowid)
    key = result.inserted_primary_key
    if key is None:
        raise RuntimeError("插入后没有取到主键")
    return int(key[0])


def columns(table: Table, names: Sequence[str]) -> list[Column[Any]]:
    return [table.c[name] for name in names]


async def check_columns(session: AsyncSession, required: Mapping[str, Sequence[str]]) -> None:
    """启动时只读检查所需的表和列，缺失时抛出 SchemaCheckError（应用不建表、不改表）。"""
    result = await session.execute(
        text("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = DATABASE()")
    )
    # 按位置解包：SQLAlchemy 2 的 Row 自带 `t` 等属性，按列别名取值会被遮住
    present = {f"{str(table).lower()}.{str(column).lower()}" for table, column in result}
    missing = sorted(
        f"{table}.{name}" for table, names in required.items() for name in names if f"{table}.{name}" not in present
    )
    if missing:
        raise SchemaCheckError("数据库缺少所需的表或列: " + ", ".join(missing))
