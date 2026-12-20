"""infra_codegen_table、infra_codegen_column 的读写。两张表标注 @TenantIgnore，没有 tenant_id 列，不经 TenantScope。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import RowMapping, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    audit_values,
    between_if_present,
    first_mapping,
    insert_returning_id,
    like_if_present,
    mark_deleted,
    mark_deleted_by,
    not_deleted,
    one_mapping,
    paginate,
)
from app.infra.models.tables import codegen_column, codegen_table


async def select_table(session: AsyncSession, table_id: int | None) -> RowMapping | None:
    """CodegenTableMapper#selectById：不存在（含 id 为 null）时为 None。"""
    if table_id is None:
        return None
    stmt = select(codegen_table).where(not_deleted(codegen_table), codegen_table.c.id == table_id).limit(1)
    return await first_mapping(session, stmt)


async def lock_table(session: AsyncSession, table_id: int | None) -> RowMapping | None:
    """在当前（READ COMMITTED）事务里锁住未删除的表定义行（FOR UPDATE），不存在或已删除时为 None。同步、删除、修改都先
    锁父表定义再动字段：同一表定义的这些写入按同一顺序串行，等到锁时按最新提交的版本重新判断是否已删除。"""
    if table_id is None:
        return None
    stmt = (
        select(codegen_table)
        .where(not_deleted(codegen_table), codegen_table.c.id == table_id)
        .limit(1)
        .with_for_update()
    )
    return await first_mapping(session, stmt)


async def lock_tables(session: AsyncSession, ids: Sequence[int]) -> None:
    """批量删除前按编号升序锁住其中未删除的表定义行（FOR UPDATE），与单个同步、删除的加锁顺序一致。"""
    stmt = (
        select(codegen_table.c.id)
        .where(not_deleted(codegen_table), codegen_table.c.id.in_(sorted(set(ids))))
        .order_by(codegen_table.c.id)
        .with_for_update()
    )
    await session.execute(stmt)


async def select_table_by_name(session: AsyncSession, table_name: str, data_source_config_id: int) -> RowMapping | None:
    """CodegenTableMapper#selectByTableNameAndDataSourceConfigId 是 selectOne：多行时 TooManyResultsError。"""
    stmt = select(codegen_table).where(
        not_deleted(codegen_table),
        codegen_table.c.table_name == table_name,
        codegen_table.c.data_source_config_id == data_source_config_id,
    )
    return await one_mapping(session, stmt)


async def select_tables_by_data_source(session: AsyncSession, data_source_config_id: int) -> list[RowMapping]:
    """CodegenTableMapper#selectListByDataSourceConfigId（没有排序条件，按主键顺序读出）。"""
    stmt = (
        select(codegen_table)
        .where(not_deleted(codegen_table), codegen_table.c.data_source_config_id == data_source_config_id)
        .order_by(codegen_table.c.id)
    )
    return list((await session.execute(stmt)).mappings())


async def select_sub_tables(session: AsyncSession, master_table_id: int, template_type: int) -> list[RowMapping]:
    stmt = (
        select(codegen_table)
        .where(
            not_deleted(codegen_table),
            codegen_table.c.template_type == template_type,
            codegen_table.c.master_table_id == master_table_id,
        )
        .order_by(codegen_table.c.id)
    )
    return list((await session.execute(stmt)).mappings())


async def select_table_page(
    session: AsyncSession,
    page: PageParam,
    table_name: str | None,
    table_comment: str | None,
    class_name: str | None,
    create_time: tuple[datetime | None, datetime | None],
) -> PageResult[RowMapping]:
    """CodegenTableMapper#selectPage：表名、表描述、类名模糊匹配，创建时间区间，按更新时间倒序。"""
    stmt = select(codegen_table).where(
        not_deleted(codegen_table),
        like_if_present(codegen_table.c.table_name, table_name),
        like_if_present(codegen_table.c.table_comment, table_comment),
        like_if_present(codegen_table.c.class_name, class_name),
        between_if_present(codegen_table.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [codegen_table.c.update_time.desc()], page)


async def select_columns(session: AsyncSession, table_id: int) -> list[RowMapping]:
    """CodegenColumnMapper#selectListByTableId：按 ordinal_position 升序。"""
    stmt = (
        select(codegen_column)
        .where(not_deleted(codegen_column), codegen_column.c.table_id == table_id)
        .order_by(codegen_column.c.ordinal_position)
    )
    return list((await session.execute(stmt)).mappings())


async def insert_table(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(codegen_table).values(row))


async def insert_column(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(codegen_column).values(row))


async def update_table(
    session: AsyncSession, table_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(codegen_table)
        .where(not_deleted(codegen_table), codegen_table.c.id == table_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def update_column(
    session: AsyncSession, column_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(codegen_column)
        .where(not_deleted(codegen_column), codegen_column.c.id == column_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_tables(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    """deleteById / deleteByIds：逻辑删除并写 updater、update_time。"""
    await session.execute(mark_deleted_by(codegen_table, now, operator, codegen_table.c.id.in_(list(ids))))


async def delete_columns_by_table_ids(session: AsyncSession, table_ids: Sequence[int]) -> None:
    """MyBatis Plus delete(wrapper) 的逻辑删除：只改 deleted。"""
    await session.execute(mark_deleted(codegen_column, codegen_column.c.table_id.in_(list(table_ids))))


async def delete_columns(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    """deleteByIds：逻辑删除并写 updater、update_time。"""
    await session.execute(mark_deleted_by(codegen_column, now, operator, codegen_column.c.id.in_(list(ids))))
