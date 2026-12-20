"""system_sms_channel、system_sms_template、system_sms_log、system_sms_code 的读写（四张表都忽略租户：Java 实体标注
@TenantIgnore；验证码另按签发租户绑定，条件由 service 传入）。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast

from sqlalchemy import ColumnElement, CursorResult, RowMapping, Select, Table, func, insert, select, update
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
from app.framework.web.params import TimeRange
from app.system.models.tables import sms_channel, sms_code, sms_log, sms_template


def _select(table: Table, *conditions: ColumnElement[bool]) -> Select[Any]:
    return select(table).where(not_deleted(table), *conditions)


async def _insert(session: AsyncSession, table: Table, values: dict[str, Any], now: datetime, op: int | None) -> int:
    row = {**values, **audit_values(now, op, insert=True)}
    return await insert_returning_id(session, insert(table).values(row))


async def _update(
    session: AsyncSession,
    table: Table,
    values: dict[str, Any],
    now: datetime,
    op: int | None,
    *conditions: ColumnElement[bool],
) -> int:
    """按条件更新未删除的行，返回匹配的行数。"""
    row = {**values, **audit_values(now, op, insert=False)}
    stmt = update(table).where(not_deleted(table), *conditions).values(row)
    result = cast(CursorResult[Any], await session.execute(stmt))
    return int(result.rowcount)


async def _delete(session: AsyncSession, table: Table, ids: Sequence[int], now: datetime, op: int | None) -> None:
    if not ids:
        return
    await session.execute(mark_deleted_by(table, now, op, table.c.id.in_(list(ids))))


# ========== 短信渠道 ==========


async def select_channel_by_id(session: AsyncSession, channel_id: int) -> RowMapping | None:
    return await first_mapping(session, _select(sms_channel, sms_channel.c.id == channel_id))


async def select_channel_list(session: AsyncSession) -> list[RowMapping]:
    """SmsChannelServiceImpl#getSmsChannelList（selectList，按主键顺序）。"""
    stmt = _select(sms_channel).order_by(sms_channel.c.id)
    return list((await session.execute(stmt)).mappings())


async def select_channel_page(
    session: AsyncSession, page: PageParam, *, signature: str | None, status: int | None, create_time: TimeRange
) -> PageResult[RowMapping]:
    """SmsChannelMapper#selectPage：按 id 倒序。"""
    stmt = _select(
        sms_channel,
        like_if_present(sms_channel.c.signature, signature),
        eq_if_present(sms_channel.c.status, status),
        between_if_present(sms_channel.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [sms_channel.c.id.desc()], page)


async def insert_channel(session: AsyncSession, values: dict[str, Any], now: datetime, op: int | None) -> int:
    return await _insert(session, sms_channel, values, now, op)


async def update_channel(
    session: AsyncSession, channel_id: int, values: dict[str, Any], now: datetime, op: int | None
) -> None:
    await _update(session, sms_channel, values, now, op, sms_channel.c.id == channel_id)


async def delete_channels(session: AsyncSession, ids: Sequence[int], now: datetime, op: int | None) -> None:
    await _delete(session, sms_channel, ids, now, op)


# ========== 短信模板 ==========


async def select_template_by_id(session: AsyncSession, template_id: int) -> RowMapping | None:
    return await first_mapping(session, _select(sms_template, sms_template.c.id == template_id))


async def select_template_by_code(session: AsyncSession, code: str) -> RowMapping | None:
    """SmsTemplateMapper#selectByCode（selectOne：多于一行按系统异常）。"""
    stmt = _select(sms_template, sms_template.c.code == code).order_by(sms_template.c.id)
    return await one_mapping(session, stmt)


async def count_template_by_channel_id(session: AsyncSession, channel_id: int) -> int:
    stmt = (
        select(func.count())
        .select_from(sms_template)
        .where(not_deleted(sms_template), sms_template.c.channel_id == channel_id)
    )
    return int((await session.execute(stmt)).scalar_one())


async def select_template_page(
    session: AsyncSession,
    page: PageParam,
    *,
    template_type: int | None,
    status: int | None,
    code: str | None,
    content: str | None,
    api_template_id: str | None,
    channel_id: int | None,
    create_time: TimeRange,
) -> PageResult[RowMapping]:
    """SmsTemplateMapper#selectPage：按 id 倒序。"""
    stmt = _select(
        sms_template,
        eq_if_present(sms_template.c.type, template_type),
        eq_if_present(sms_template.c.status, status),
        like_if_present(sms_template.c.code, code),
        like_if_present(sms_template.c.content, content),
        like_if_present(sms_template.c.api_template_id, api_template_id),
        eq_if_present(sms_template.c.channel_id, channel_id),
        between_if_present(sms_template.c.create_time, *create_time),
    )
    return await paginate(session, stmt, [sms_template.c.id.desc()], page)


async def select_template_list_by_status(session: AsyncSession, status: int) -> list[RowMapping]:
    stmt = _select(sms_template, sms_template.c.status == status).order_by(sms_template.c.id)
    return list((await session.execute(stmt)).mappings())


async def insert_template(session: AsyncSession, values: dict[str, Any], now: datetime, op: int | None) -> int:
    return await _insert(session, sms_template, values, now, op)


async def update_template(
    session: AsyncSession, template_id: int, values: dict[str, Any], now: datetime, op: int | None
) -> None:
    await _update(session, sms_template, values, now, op, sms_template.c.id == template_id)


async def delete_templates(session: AsyncSession, ids: Sequence[int], now: datetime, op: int | None) -> None:
    await _delete(session, sms_template, ids, now, op)


# ========== 短信日志 ==========


async def select_log_by_id(session: AsyncSession, log_id: int) -> RowMapping | None:
    return await first_mapping(session, _select(sms_log, sms_log.c.id == log_id))


async def select_log_by_serial_no(session: AsyncSession, serial_no: str, channel_code: str) -> RowMapping | None:
    """SmsLogMapper#selectByApiSerialNo（selectOne），另限定日志的渠道编码为回调的渠道。"""
    stmt = _select(sms_log, sms_log.c.api_serial_no == serial_no, sms_log.c.channel_code == channel_code).order_by(
        sms_log.c.id
    )
    return await one_mapping(session, stmt)


async def select_log_page(
    session: AsyncSession,
    page: PageParam,
    *,
    channel_id: int | None,
    template_id: int | None,
    mobile: str | None,
    send_status: int | None,
    send_time: TimeRange,
    receive_status: int | None,
    receive_time: TimeRange,
) -> PageResult[RowMapping]:
    """SmsLogMapper#selectPage：按 id 倒序。"""
    stmt = _select(
        sms_log,
        eq_if_present(sms_log.c.channel_id, channel_id),
        eq_if_present(sms_log.c.template_id, template_id),
        like_if_present(sms_log.c.mobile, mobile),
        eq_if_present(sms_log.c.send_status, send_status),
        between_if_present(sms_log.c.send_time, *send_time),
        eq_if_present(sms_log.c.receive_status, receive_status),
        between_if_present(sms_log.c.receive_time, *receive_time),
    )
    return await paginate(session, stmt, [sms_log.c.id.desc()], page)


async def insert_log(session: AsyncSession, values: dict[str, Any], now: datetime, op: int | None) -> int:
    return await _insert(session, sms_log, values, now, op)


async def update_log(session: AsyncSession, log_id: int, values: dict[str, Any], now: datetime) -> None:
    """后台回写发送结果（没有操作人，不写 updater）。"""
    await _update(session, sms_log, values, now, None, sms_log.c.id == log_id)


async def update_log_of_channel(
    session: AsyncSession, log_id: int, channel_code: str, values: dict[str, Any], now: datetime
) -> None:
    """回调回写接收结果：只更新该渠道发出的日志。"""
    await _update(session, sms_log, values, now, None, sms_log.c.id == log_id, sms_log.c.channel_code == channel_code)


# ========== 短信验证码 ==========


async def select_last_code_by_mobile(session: AsyncSession, mobile: str, scene: int | None) -> RowMapping | None:
    """SmsCodeMapper#selectLastByMobile：手机号（与场景）最新的一条（跨租户）。"""
    stmt = (
        _select(sms_code, sms_code.c.mobile == mobile, eq_if_present(sms_code.c.scene, scene))
        .order_by(sms_code.c.id.desc())
        .limit(1)
    )
    return await first_mapping(session, stmt)


async def insert_code(session: AsyncSession, values: dict[str, Any], now: datetime, op: int | None) -> int:
    return await _insert(session, sms_code, values, now, op)


async def claim_code(
    session: AsyncSession,
    code_id: int,
    *,
    tenant_id: int,
    mobile: str,
    scene: int,
    used_ip: str,
    now: datetime,
    op: int | None,
) -> int:
    """按「未使用」条件认领验证码（同时带签发租户、手机号与场景），返回更新的行数。"""
    values = {"used": 1, "used_time": now, "used_ip": used_ip}
    return await _update(
        session,
        sms_code,
        values,
        now,
        op,
        sms_code.c.id == code_id,
        sms_code.c.used == 0,
        sms_code.c.tenant_id == tenant_id,
        sms_code.c.mobile == mobile,
        sms_code.c.scene == scene,
    )
