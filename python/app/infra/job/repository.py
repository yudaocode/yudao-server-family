"""infra_job 的读写。JobDO 是 @TenantIgnore 实体，没有 tenant_id 列，不经 TenantScope。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, RowMapping, Select, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    audit_values,
    eq_if_present,
    first_mapping,
    insert_returning_id,
    like_if_present,
    mark_deleted_by,
    not_deleted,
    one_mapping,
    paginate,
)
from app.infra.models.tables import job


def _select(*conditions: ColumnElement[bool]) -> Select[Any]:
    return select(job).where(not_deleted(job), *conditions)


async def select_by_id(session: AsyncSession, job_id: int) -> RowMapping | None:
    """selectById：按主键，逻辑删除过滤。"""
    return await first_mapping(session, _select(job.c.id == job_id).limit(1))


async def select_by_handler_name(session: AsyncSession, handler_name: str) -> RowMapping | None:
    """JobMapper#selectByHandlerName 是 selectOne：多于一行时 TooManyResultsException（系统异常）。"""
    return await one_mapping(session, _select(job.c.handler_name == handler_name).order_by(job.c.id))


async def select_other_by_handler_name(session: AsyncSession, handler_name: str, job_id: int) -> RowMapping | None:
    """其它未删除任务是否占用了这个处理器名（修改改名时的校验），取第一行。"""
    stmt = _select(job.c.handler_name == handler_name, job.c.id != job_id).order_by(job.c.id).limit(1)
    return await first_mapping(session, stmt)


async def select_all(session: AsyncSession) -> list[RowMapping]:
    """selectList()：全部未删除任务，按编号升序（启动加载与「同步」）。"""
    return list((await session.execute(_select().order_by(job.c.id))).mappings())


async def select_by_ids(session: AsyncSession, ids: Sequence[int]) -> list[RowMapping]:
    if not ids:
        return []
    return list((await session.execute(_select(job.c.id.in_(list(ids))).order_by(job.c.id))).mappings())


async def select_matching(session: AsyncSession, *conditions: ColumnElement[bool]) -> list[RowMapping]:
    """按任意条件读未删除任务（写库结果不确定时对齐调度用）。"""
    return list((await session.execute(_select(*conditions).order_by(job.c.id))).mappings())


async def select_page(
    session: AsyncSession, page: PageParam, name: str | None, status: int | None, handler_name: str | None
) -> PageResult[RowMapping]:
    """JobMapper#selectPage：likeIfPresent name，eqIfPresent status，likeIfPresent handler_name，id 倒序。"""
    stmt = _select(
        like_if_present(job.c.name, name),
        eq_if_present(job.c.status, status),
        like_if_present(job.c.handler_name, handler_name),
    )
    return await paginate(session, stmt, [job.c.id.desc()], page)


async def insert_job(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    """JobServiceImpl#createJob 在事务里：插入后回填生成键越界（MySQL 负数编号）时整体回滚。"""
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(job).values(row), rollback_on_key_overflow=True)


async def update_by_id(
    session: AsyncSession, job_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(job)
        .where(not_deleted(job), job.c.id == job_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_by_ids(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    if not ids:
        return
    await session.execute(mark_deleted_by(job, now, operator, job.c.id.in_(list(ids))))
