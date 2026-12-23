"""查询与写入的统一入口：逻辑删除、条件拼接（xxxIfPresent）、审计字段、主键生成、按唯一语义取一行、分页与
FIND_IN_SET。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast

from sqlalchemy import Boolean, CursorResult, Insert, RowMapping, Select, Table, Update, func, text, true, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.compiler import SQLCompiler
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.functions import FunctionElement

from app.framework.common.pojo import PAGE_SIZE_NONE, PageParam, PageParamNullError, PageResult
from app.framework.common.util.text import has_text
from app.framework.db.database import TooManyResultsError
from app.framework.db.db_type import MYSQL, ORACLE, POSTGRESQL, SQLSERVER


def not_deleted(table: Table) -> ColumnElement[bool]:
    """逻辑删除条件 `表.deleted = 0`。"""
    condition: ColumnElement[bool] = table.c.deleted == 0
    return condition


def mark_deleted(table: Table, *conditions: ColumnElement[bool]) -> Update:
    """逻辑删除：只改 deleted 列、只改未删除的行（与 MyBatis-Plus 逻辑删除生成的 UPDATE 一致）。"""
    return update(table).where(not_deleted(table), *conditions).values(deleted=1)


def mark_deleted_by(table: Table, now: datetime, operator: int | None, *conditions: ColumnElement[bool]) -> Update:
    """逻辑删除并按 DefaultDBFieldHandler#updateFill 补 update_time 与 updater：实体继承 BaseDO 时，MyBatis-Plus
    3.5.18 的 deleteById、deleteByIds 生成 `SET updater=?, update_time=?, deleted=1 ... AND deleted=0`。

    updater 总在 SET 里：没有登录用户时绑定 null，写成 SQL NULL（Java 9be291b8 两库实跑匿名刷新过期令牌的
    deleteById，updater 由原值变为 NULL）。按条件的 delete(Wrapper) 不填充，用 `mark_deleted`。"""
    return mark_deleted(table, *conditions).values(
        update_time=now, updater=str(operator) if operator is not None else None
    )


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
    """DefaultDBFieldHandler：写入 create_time/update_time 与 creator/updater。

    creator、updater 是 MyBatis-Plus 的填充列，INSERT 与 updateById 的 SET 里总带着它们：有登录用户时写用户编号，
    匿名时绑定 null、写成 SQL NULL（不是列默认值；Java 9be291b8 两库实跑匿名登录的令牌行、登录日志与用户行）。"""
    who = str(operator) if operator is not None else None
    values: dict[str, Any] = {"update_time": now, "updater": who}
    if insert:
        values["create_time"] = now
        values["creator"] = who
    return values


def auto_id(value: int | None) -> dict[str, Any]:
    """创建接口请求体里的 id 对应 MyBatis-Plus IdType.AUTO（yudao `id-type: NONE` 在 MySQL 上适配为 AUTO）的写法：
    实体经 BeanUtils 同名映射带上 id，非 null 时 INSERT 照写该列（主键冲突按系统异常）；null、0 由数据库自增（Java
    写入 0 时 MySQL 默认 sql_mode 同样自增）。负数照写，写入后回填生成键越界，见 insert_returning_id（同 Go
    `db.AutoID` + `CheckGeneratedKey`）。"""
    return {"id": value} if value is not None and value != 0 else {}


_LONG_MAX = 2**63 - 1


class GeneratedKeyOverflowError(RuntimeError):
    """MySQL 写入负数主键后，Connector/J 9.7.0 把生成键按 BIGINT UNSIGNED 返回（-5 为 18446744073709551611），
    MyBatis 3.5.19 以 Long 读取时越界抛 ExecutorException（根因 SQLDataException），按系统异常返回。"""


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
    """PostgreSQL、Oracle 上表的主键序列：`SEQUENCE_OVERRIDES` 登记的取登记值，其余为 `<表名>_seq`。"""
    return SEQUENCE_OVERRIDES.get(table, table + "_seq")


async def insert_returning_id(
    session: AsyncSession, stmt: Insert, *, pk: str = "id", rollback_on_key_overflow: bool = False
) -> int:
    """执行插入，返回主键。MySQL 取 OK 包的 insert id（显式写入非 0 主键时就是该值；写 0 时照常自增，与 MyBatis
    useGeneratedKeys 回填一致）。PostgreSQL、Oracle 的表没有默认值：先取 `sequence_name(表名)` 的 nextval 写入主键列再
    插入，对应 Java 在这两种库上的 `IdType.INPUT` + `@KeySequence`（SelectKeyGenerator 插入前无条件覆盖主键，请求里带的
    主键不生效）。SQL Server 是自增列，由 SQLAlchemy 用 OUTPUT 取回。主键列默认为 `id`，代码生成的表按 @TableId 所在的列
    传 pk。所有插入都经这里。

    MySQL 写入负数主键时 OK 包的 insert id 是无符号的（大于 Long 上限），按 GeneratedKeyOverflowError 结束：Java 的创建
    方法没有事务时 insert 已自动提交、行保留，这里先提交再抛出；有 @Transactional / @DSTransactional 的（角色、用户、
    租户、定时任务）传 rollback_on_key_overflow=True，整体回滚（MyBatis-Plus 3.5.18.1 + MySQL 8.4 实跑，公共 E2E
    test_system_explicit_id、test_job_binding）。"""
    kind = session.get_bind().dialect.name
    if kind in (POSTGRESQL, ORACLE):
        sequence = sequence_name(cast(Table, stmt.table).name)
        sql = f"SELECT nextval('{sequence}')" if kind == POSTGRESQL else f"SELECT {sequence}.nextval FROM dual"
        next_id = int((await session.execute(text(sql))).scalar_one())
        await session.execute(stmt.values({pk: next_id}))
        return next_id
    result = cast(CursorResult[Any], await session.execute(stmt))
    # OceanBase 显式写入负数时可能不返回 insert id。SQLAlchemy 的主键结果保留显式值，
    # 无论驱动返回有符号还是无符号编号，都要按 Connector/J 的生成键检查越界。
    key = result.inserted_primary_key
    value = key[0] if key and key[0] else result.lastrowid
    if value is None:
        raise RuntimeError("插入后没有取到主键")
    generated_id = int(value)
    if not 0 < generated_id <= _LONG_MAX:
        if not rollback_on_key_overflow:
            await session.commit()
        raise GeneratedKeyOverflowError(
            "Error getting generated key or setting result to parameter object. Cause: java.sql.SQLDataException: "
            f"Value '{generated_id % (1 << 64)}' is outside of valid range for type java.lang.Long"
        )
    return generated_id


class find_in_set(FunctionElement[bool]):
    """yudao SqlDialectUtils 的 FIND_IN_SET：值在逗号分隔的列里。MySQL `FIND_IN_SET(?, 列) > 0`，PostgreSQL
    `POSITION(',' || CAST(? AS VARCHAR) || ',' IN ',' || 列 || ',') > 0`（同 Go 参照 `db.FindInSet`），Oracle
    `INSTR(',' || 列 || ',', ',' || ? || ',') > 0`（同 DbTypeEnum.ORACLE），SQL Server
    `CHARINDEX(',' + CAST(? AS nvarchar(255)) + ',', ',' + 列 + ',') > 0`。"""

    type = Boolean()
    inherit_cache = True
    name = "find_in_set"
    # 各方言生成的都是完整的条件：没有原生布尔的方言不再补 `= 1`（Oracle、SQL Server 会报语法错误）
    _is_implicitly_boolean = True


@compiles(find_in_set, MYSQL)
def _find_in_set_mysql(element: find_in_set, compiler: SQLCompiler, **kw: Any) -> str:
    value, column = list(element.clauses)
    return f"FIND_IN_SET({compiler.process(value, **kw)}, {compiler.process(column, **kw)}) > 0"


@compiles(find_in_set, ORACLE)
def _find_in_set_oracle(element: find_in_set, compiler: SQLCompiler, **kw: Any) -> str:
    value, column = list(element.clauses)
    return f"INSTR(',' || {compiler.process(column, **kw)} || ',', ',' || {compiler.process(value, **kw)} || ',') > 0"


@compiles(find_in_set, SQLSERVER)
def _find_in_set_sqlserver(element: find_in_set, compiler: SQLCompiler, **kw: Any) -> str:
    value, column = list(element.clauses)
    return (
        f"CHARINDEX(',' + CAST({compiler.process(value, **kw)} AS nvarchar(255)) + ',', "
        f"',' + {compiler.process(column, **kw)} + ',') > 0"
    )


@compiles(find_in_set, POSTGRESQL)
def _find_in_set_postgresql(element: find_in_set, compiler: SQLCompiler, **kw: Any) -> str:
    value, column = list(element.clauses)
    return (
        f"POSITION(',' || CAST({compiler.process(value, **kw)} AS VARCHAR) || ',' IN ',' || "
        f"{compiler.process(column, **kw)} || ',') > 0"
    )
