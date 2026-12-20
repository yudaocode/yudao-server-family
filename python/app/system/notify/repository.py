"""system_notify_template（@TenantIgnore，不带租户条件）与 system_notify_message（带 tenant_id）的读写。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, RowMapping, Select, func, insert, select, update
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
    one_mapping,
    paginate,
)
from app.framework.tenant import TenantScope
from app.framework.web.params import TimeRange
from app.system.models.tables import notify_message, notify_template

# ========== 站内信模板（忽略租户：NotifyTemplateDO 标注 @TenantIgnore） ==========


def _select_template(*conditions: ColumnElement[bool]) -> Select[Any]:
    return select(notify_template).where(not_deleted(notify_template), *conditions)


async def select_template_by_id(session: AsyncSession, template_id: int) -> RowMapping | None:
    return await first_mapping(session, _select_template(notify_template.c.id == template_id))


async def select_template_by_code(session: AsyncSession, code: str) -> RowMapping | None:
    """NotifyTemplateMapper#selectByCode（selectOne：多于一行按系统异常）。"""
    return await one_mapping(session, _select_template(notify_template.c.code == code).order_by(notify_template.c.id))


async def select_template_page(
    session: AsyncSession,
    page: PageParam,
    code: str | None,
    name: str | None,
    status: int | None,
    create_time: TimeRange,
) -> PageResult[RowMapping]:
    """NotifyTemplateMapper#selectPage：likeIfPresent code、name，eqIfPresent status，betweenIfPresent createTime，按 id
    倒序。"""
    stmt = _select_template(
        like_if_present(notify_template.c.code, code),
        like_if_present(notify_template.c.name, name),
        eq_if_present(notify_template.c.status, status),
        between_if_present(notify_template.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [notify_template.c.id.desc()], page)


async def select_template_list_by_status(session: AsyncSession, status: int) -> list[RowMapping]:
    stmt = _select_template(notify_template.c.status == status).order_by(notify_template.c.id)
    return list((await session.execute(stmt)).mappings())


async def insert_template(session: AsyncSession, values: dict[str, Any], now: datetime, operator: int | None) -> int:
    row = {**values, **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(notify_template).values(row))


async def update_template(
    session: AsyncSession, template_id: int, values: dict[str, Any], now: datetime, operator: int | None
) -> None:
    stmt = (
        update(notify_template)
        .where(not_deleted(notify_template), notify_template.c.id == template_id)
        .values({**values, **audit_values(now, operator, insert=False)})
    )
    await session.execute(stmt)


async def delete_templates(session: AsyncSession, ids: Sequence[int], now: datetime, operator: int | None) -> None:
    if not ids:
        return
    await session.execute(mark_deleted_by(notify_template, now, operator, notify_template.c.id.in_(list(ids))))


# ========== 站内信（按租户） ==========


def _select_message(scope: TenantScope, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(notify_message).where(scope.where(notify_message), not_deleted(notify_message), *conditions)


def _unread_of(user_id: int, user_type: int) -> list[ColumnElement[bool]]:
    return [
        notify_message.c.user_id == user_id,
        notify_message.c.user_type == user_type,
        notify_message.c.read_status == 0,
    ]


async def insert_message(
    session: AsyncSession, scope: TenantScope, values: dict[str, Any], now: datetime, operator: int | None
) -> int:
    row = {**values, "tenant_id": scope.insert_id(), **audit_values(now, operator, insert=True)}
    return await insert_returning_id(session, insert(notify_message).values(row))


async def select_message_by_id(session: AsyncSession, scope: TenantScope, message_id: int) -> RowMapping | None:
    return await first_mapping(session, _select_message(scope, notify_message.c.id == message_id))


async def select_message_page(
    session: AsyncSession,
    scope: TenantScope,
    page: PageParam,
    *,
    user_id: int | None,
    user_type: int | None,
    template_code: str | None,
    template_type: int | None,
    create_time: TimeRange,
) -> PageResult[RowMapping]:
    """NotifyMessageMapper#selectPage(NotifyMessagePageReqVO)。"""
    stmt = _select_message(
        scope,
        eq_if_present(notify_message.c.user_id, user_id),
        eq_if_present(notify_message.c.user_type, user_type),
        like_if_present(notify_message.c.template_code, template_code),
        eq_if_present(notify_message.c.template_type, template_type),
        between_if_present(notify_message.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [notify_message.c.id.desc()], page)


async def select_my_message_page(
    session: AsyncSession,
    scope: TenantScope,
    page: PageParam,
    *,
    read_status: bool | None,
    create_time: TimeRange,
    user_id: int,
    user_type: int,
) -> PageResult[RowMapping]:
    """NotifyMessageMapper#selectPage(NotifyMessageMyPageReqVO, userId, userType)。"""
    stmt = _select_message(
        scope,
        eq_if_present(notify_message.c.read_status, read_status),
        between_if_present(notify_message.c.create_time, *create_time),
        notify_message.c.user_id == user_id,
        notify_message.c.user_type == user_type,
    )
    return await paginate(session, stmt, [notify_message.c.id.desc()], page)


async def select_unread_list(
    session: AsyncSession, scope: TenantScope, user_id: int, user_type: int, size: int
) -> list[RowMapping]:
    """NotifyMessageMapper#selectUnreadListByUserIdAndUserType（selectListLimitN，size 已确认大于 0）。"""
    stmt = _select_message(scope, *_unread_of(user_id, user_type)).order_by(notify_message.c.id.desc()).limit(size)
    return list((await session.execute(stmt)).mappings())


async def select_unread_count(session: AsyncSession, scope: TenantScope, user_id: int, user_type: int) -> int:
    stmt = (
        select(func.count())
        .select_from(notify_message)
        .where(scope.where(notify_message), not_deleted(notify_message), *_unread_of(user_id, user_type))
    )
    return int((await session.execute(stmt)).scalar_one())


async def update_list_read(
    session: AsyncSession,
    scope: TenantScope,
    ids: Sequence[int] | None,
    user_id: int,
    user_type: int,
    now: datetime,
    operator: int | None,
) -> None:
    """NotifyMessageMapper#updateListRead：只改当前用户未读的消息，写 read_status、read_time 与更新人；ids 为 None 时
    是全部（updateListRead(userId, userType)）。"""
    conditions = [scope.where(notify_message), not_deleted(notify_message), *_unread_of(user_id, user_type)]
    if ids is not None:
        conditions.append(notify_message.c.id.in_(list(ids)))
    stmt = (
        update(notify_message)
        .where(*conditions)
        .values(read_status=True, read_time=now, **audit_values(now, operator, insert=False))
    )
    await session.execute(stmt)
