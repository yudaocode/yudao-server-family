"""infra_file_config、infra_file 的读写。三张文件表的 DO 标注 @TenantIgnore，没有 tenant_id 列，不经 TenantScope。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, RowMapping, Select, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    audit_values,
    between_if_present,
    eq_if_present,
    first_mapping,
    insert_returning_id,
    like_if_present,
    mark_deleted_by,
    not_deleted,
    paginate,
)
from app.infra.models.tables import file, file_config

# ========== 文件配置 ==========


def _select_config(*conditions: ColumnElement[bool]) -> Select[Any]:
    return select(file_config).where(not_deleted(file_config), *conditions)


async def select_config(session: AsyncSession, config_id: int) -> RowMapping | None:
    return await first_mapping(session, _select_config(file_config.c.id == config_id).limit(1))


async def select_master_configs(session: AsyncSession) -> list[RowMapping]:
    """FileConfigMapper#selectByMaster 是 selectOne：取两行即可判断是否多于一行。"""
    stmt = _select_config(file_config.c.master == True).order_by(file_config.c.id).limit(2)  # noqa: E712
    return list((await session.execute(stmt)).mappings())


async def lock_configs(session: AsyncSession) -> dict[int, RowMapping]:
    """按编号顺序锁住全部未删除的配置行（SELECT … FOR UPDATE），返回编号到行的映射。"""
    stmt = _select_config().order_by(file_config.c.id).with_for_update()
    return {row["id"]: row for row in (await session.execute(stmt)).mappings()}


async def select_config_page(
    session: AsyncSession,
    page: PageParam,
    name: str | None,
    storage: int | None,
    create_time: tuple[datetime | None, datetime | None],
) -> PageResult[RowMapping]:
    """FileConfigMapper#selectPage：名称模糊、存储器精确、创建时间区间，编号倒序。"""
    stmt = _select_config(
        like_if_present(file_config.c.name, name),
        eq_if_present(file_config.c.storage, storage),
        between_if_present(file_config.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [file_config.c.id.desc()], page)


async def insert_config(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(file_config).values(row))


async def update_configs(
    session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None, *conditions: ColumnElement[bool]
) -> None:
    stmt = (
        update(file_config)
        .where(not_deleted(file_config), *conditions)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_configs(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    if not ids:
        return
    await session.execute(mark_deleted_by(file_config, now, operator, file_config.c.id.in_(list(ids))))


# ========== 文件 ==========


def _select_file(*conditions: ColumnElement[bool]) -> Select[Any]:
    return select(file).where(not_deleted(file), *conditions)


async def select_file(session: AsyncSession, file_id: int) -> RowMapping | None:
    return await first_mapping(session, _select_file(file.c.id == file_id).limit(1))


async def select_files(session: AsyncSession, ids: Sequence[int]) -> list[RowMapping]:
    if not ids:
        return []
    stmt = _select_file(file.c.id.in_(list(ids))).order_by(file.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_latest_file(session: AsyncSession, config_id: int, path: str) -> RowMapping | None:
    """FileMapper#selectByConfigIdAndPath：同一路径有多条记录时取编号最大的一条。"""
    stmt = _select_file(file.c.config_id == config_id, file.c.path == path).order_by(file.c.id.desc()).limit(1)
    return await first_mapping(session, stmt)


async def select_file_page(
    session: AsyncSession,
    page: PageParam,
    path: str | None,
    type_: str | None,
    create_time: tuple[datetime | None, datetime | None],
) -> PageResult[RowMapping]:
    """FileMapper#selectPage：路径、类型模糊，创建时间区间，编号倒序。"""
    stmt = _select_file(
        like_if_present(file.c.path, path),
        like_if_present(file.c.type, type_),
        between_if_present(file.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [file.c.id.desc()], page)


async def insert_file(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(file).values(row))


async def delete_files(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    if not ids:
        return
    await session.execute(mark_deleted_by(file, now, operator, file.c.id.in_(list(ids))))
