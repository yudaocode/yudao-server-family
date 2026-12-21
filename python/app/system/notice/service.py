"""通知公告，对应 Java NoticeServiceImpl。system_notice 继承 BaseDO（没有 @TenantIgnore），按租户隔离。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database, auto_id
from app.framework.tenant import TenantScope
from app.system.enums import NOTICE_NOT_FOUND
from app.system.notice import repository
from app.system.notice.schemas import NoticeSaveReqVO


class NoticeService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def create_notice(self, scope: TenantScope, operator: int | None, req: NoticeSaveReqVO) -> int:
        """NoticeServiceImpl#createNotice：BeanUtils 同名复制（含 id）。status 为 null 时不写、取列默认值 0；content 为
        null 时按 MySQL、PostgreSQL 非空约束报系统异常（金仓允许 NULL）。"""
        assert req.title is not None and req.type is not None
        if req.content is None:
            raise RuntimeError("system_notice.content 不能为 null")
        values: dict[str, Any] = {"title": req.title, "type": req.type, "content": req.content}
        if req.status is not None:
            values["status"] = req.status
        values |= auto_id(req.id)
        async with self._db.session() as session, session.begin():
            return await repository.insert_notice(session, scope, values, self._db.now(), operator)

    async def update_notice(self, scope: TenantScope, operator: int | None, req: NoticeSaveReqVO) -> None:
        """NoticeServiceImpl#updateNotice：id 为 null 时跳过存在校验，updateById 也不更新任何行；只写非 null 的字段。"""
        assert req.title is not None and req.type is not None
        if req.id is None:
            return
        values: dict[str, Any] = {"title": req.title, "type": req.type}
        if req.content is not None:
            values["content"] = req.content
        if req.status is not None:
            values["status"] = req.status
        async with self._db.session() as session, session.begin():
            await self._validate_notice_exists(session, scope, req.id)
            await repository.update_by_id(session, scope, req.id, values, self._db.now(), operator)

    async def delete_notice(self, scope: TenantScope, operator: int | None, notice_id: int) -> None:
        async with self._db.session() as session, session.begin():
            await self._validate_notice_exists(session, scope, notice_id)
            await repository.delete_by_ids(session, scope, [notice_id], self._db.now(), operator)

    async def delete_notice_list(self, scope: TenantScope, operator: int | None, ids: Sequence[int]) -> None:
        """NoticeServiceImpl#deleteNoticeList：直接 deleteByIds，不校验存在；null 成员匹配不到行。"""
        async with self._db.session() as session, session.begin():
            await repository.delete_by_ids(session, scope, ids, self._db.now(), operator)

    async def get_notice(self, scope: TenantScope, notice_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_by_id(session, scope, notice_id)

    async def get_notice_page(
        self, scope: TenantScope, page: PageParam, title: str | None, status: int | None
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_page(session, scope, page, title, status)

    @staticmethod
    async def _validate_notice_exists(session: AsyncSession, scope: TenantScope, notice_id: int) -> None:
        if await repository.select_by_id(session, scope, notice_id) is None:
            raise ServiceException.of(NOTICE_NOT_FOUND)
