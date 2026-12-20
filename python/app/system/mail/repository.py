"""system_mail_account、system_mail_template、system_mail_log 的读写（三张表都忽略租户：Java 实体标注
@TenantIgnore）。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, RowMapping, Select, Table, func, insert, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.pojo import PageParam, PageResult
from app.framework.common.util.text import is_blank
from app.framework.db import (
    audit_values,
    between_if_present,
    eq_if_present,
    find_in_set,
    first_mapping,
    insert_returning_id,
    like_if_present,
    mark_deleted_by,
    not_deleted,
    one_mapping,
    paginate,
)
from app.framework.web.params import TimeRange
from app.system.models.tables import mail_account, mail_log, mail_template


def _select(table: Table, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(table).where(not_deleted(table), *conditions)


async def _insert(session: AsyncSession, table: Table, values: dict[str, Any], now: datetime, op: int | None) -> int:
    row = {**values, **audit_values(now, op, insert=True)}
    return await insert_returning_id(session, insert(table).values(row))


async def _update(
    session: AsyncSession, table: Table, row_id: int, values: dict[str, Any], now: datetime, op: int | None
) -> None:
    stmt = (
        update(table)
        .where(not_deleted(table), table.c.id == row_id)
        .values({**values, **audit_values(now, op, insert=False)})
    )
    await session.execute(stmt)


async def _delete(session: AsyncSession, table: Table, ids: Sequence[int], now: datetime, op: int | None) -> None:
    if not ids:
        return
    await session.execute(mark_deleted_by(table, now, op, table.c.id.in_(list(ids))))


# ========== 邮箱账号 ==========


async def select_account_by_id(session: AsyncSession, account_id: int) -> RowMapping | None:
    return await first_mapping(session, _select(mail_account, mail_account.c.id == account_id))


async def select_account_list(session: AsyncSession) -> list[RowMapping]:
    """MailAccountServiceImpl#getMailAccountList（selectList，按主键顺序）。"""
    stmt = _select(mail_account).order_by(mail_account.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_account_page(
    session: AsyncSession, page: PageParam, mail: str | None, username: str | None
) -> PageResult[RowMapping]:
    """MailAccountMapper#selectPage：likeIfPresent mail、username，按 id 倒序。"""
    stmt = _select(
        mail_account, like_if_present(mail_account.c.mail, mail), like_if_present(mail_account.c.username, username)
    )
    return await paginate(session, stmt, [mail_account.c.id.desc()], page)


async def insert_account(session: AsyncSession, values: dict[str, Any], now: datetime, op: int | None) -> int:
    return await _insert(session, mail_account, values, now, op)


async def update_account(
    session: AsyncSession, account_id: int, values: dict[str, Any], now: datetime, op: int | None
) -> None:
    await _update(session, mail_account, account_id, values, now, op)


async def delete_accounts(session: AsyncSession, ids: Sequence[int], now: datetime, op: int | None) -> None:
    await _delete(session, mail_account, ids, now, op)


# ========== 邮件模板 ==========


async def select_template_by_id(session: AsyncSession, template_id: int) -> RowMapping | None:
    return await first_mapping(session, _select(mail_template, mail_template.c.id == template_id))


async def select_template_by_code(session: AsyncSession, code: str) -> RowMapping | None:
    """MailTemplateMapper#selectByCode（selectOne：多于一行按系统异常）。"""
    stmt = _select(mail_template, mail_template.c.code == code).order_by(mail_template.c.id)
    return await one_mapping(session, stmt)


async def count_template_by_account_id(session: AsyncSession, account_id: int) -> int:
    stmt = (
        select(func.count())
        .select_from(mail_template)
        .where(not_deleted(mail_template), mail_template.c.account_id == account_id)
    )
    return int((await session.execute(stmt)).scalar_one())


async def select_template_page(
    session: AsyncSession,
    page: PageParam,
    *,
    status: int | None,
    code: str | None,
    name: str | None,
    account_id: int | None,
    create_time: TimeRange,
) -> PageResult[RowMapping]:
    """MailTemplateMapper#selectPage：按 id 倒序。"""
    stmt = _select(
        mail_template,
        eq_if_present(mail_template.c.status, status),
        like_if_present(mail_template.c.code, code),
        like_if_present(mail_template.c.name, name),
        eq_if_present(mail_template.c.account_id, account_id),
        between_if_present(mail_template.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [mail_template.c.id.desc()], page)


async def select_template_list_by_status(session: AsyncSession, status: int) -> list[RowMapping]:
    stmt = _select(mail_template, mail_template.c.status == status).order_by(mail_template.c.id)
    return list((await session.execute(stmt)).mappings())


async def insert_template(session: AsyncSession, values: dict[str, Any], now: datetime, op: int | None) -> int:
    return await _insert(session, mail_template, values, now, op)


async def update_template(
    session: AsyncSession, template_id: int, values: dict[str, Any], now: datetime, op: int | None
) -> None:
    await _update(session, mail_template, template_id, values, now, op)


async def delete_templates(session: AsyncSession, ids: Sequence[int], now: datetime, op: int | None) -> None:
    await _delete(session, mail_template, ids, now, op)


# ========== 邮件日志 ==========


async def select_log_by_id(session: AsyncSession, log_id: int) -> RowMapping | None:
    return await first_mapping(session, _select(mail_log, mail_log.c.id == log_id))


async def select_log_page(
    session: AsyncSession,
    page: PageParam,
    *,
    user_id: int | None,
    user_type: int | None,
    to_mail: str | None,
    account_id: int | None,
    template_id: int | None,
    send_status: int | None,
    send_time: TimeRange,
) -> PageResult[RowMapping]:
    """MailLogMapper#selectPage：toMail 按 Hutool StrUtil.isNotBlank（NBSP、U+3000、U+FEFF 等也算空白）非空白时按
    MyBatisUtils.findInSet 精确匹配（值不去空白）；按 id 倒序。"""
    to_mail_condition: ColumnElement[bool] = true()
    if to_mail is not None and not is_blank(to_mail):
        to_mail_condition = find_in_set(to_mail, mail_log.c.to_mails)
    stmt = _select(
        mail_log,
        eq_if_present(mail_log.c.user_id, user_id),
        eq_if_present(mail_log.c.user_type, user_type),
        to_mail_condition,
        eq_if_present(mail_log.c.account_id, account_id),
        eq_if_present(mail_log.c.template_id, template_id),
        eq_if_present(mail_log.c.send_status, send_status),
        between_if_present(mail_log.c.send_time, *send_time),
    )
    return await paginate(session, stmt, [mail_log.c.id.desc()], page)


async def insert_log(session: AsyncSession, values: dict[str, Any], now: datetime, op: int | None) -> int:
    return await _insert(session, mail_log, values, now, op)


async def update_log(session: AsyncSession, log_id: int, values: dict[str, Any], now: datetime, op: int | None) -> None:
    await _update(session, mail_log, log_id, values, now, op)
