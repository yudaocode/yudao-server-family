"""岗位，对应 Java PostServiceImpl。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.enums import STATUS_ENABLE
from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database, auto_id
from app.framework.tenant import TenantScope
from app.system.enums import POST_CODE_DUPLICATE, POST_NAME_DUPLICATE, POST_NOT_ENABLE, POST_NOT_FOUND
from app.system.models.tables import post
from app.system.post import repository
from app.system.post.schemas import PostSaveReqVO


class PostService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def create_post(self, scope: TenantScope, operator: int | None, req: PostSaveReqVO) -> int:
        assert req.name is not None and req.code is not None and req.sort is not None
        async with self._db.session() as session, session.begin():
            await self._validate_for_create_or_update(session, scope, None, req.name, req.code)
            if req.status is None:
                # system_post.status NOT NULL 且没有默认值：Java 插入时报 SQL 异常
                raise RuntimeError("system_post.status 不能为 null")
            values: dict[str, Any] = {"name": req.name, "code": req.code, "sort": req.sort, "status": req.status}
            if req.remark is not None:
                values["remark"] = req.remark
            values |= auto_id(req.id)
            return await repository.insert_post(session, scope, values, self._db.now(), operator)

    async def update_post(self, scope: TenantScope, operator: int | None, req: PostSaveReqVO) -> None:
        assert req.name is not None and req.code is not None and req.sort is not None
        async with self._db.session() as session, session.begin():
            await self._validate_for_create_or_update(session, scope, req.id, req.name, req.code)
            if req.id is None:
                return
            values: dict[str, Any] = {"name": req.name, "code": req.code, "sort": req.sort}
            if req.status is not None:
                values["status"] = req.status
            if req.remark is not None:
                values["remark"] = req.remark
            await repository.update_by_id(session, scope, req.id, values, self._db.now(), operator)

    async def delete_post(self, scope: TenantScope, operator: int | None, post_id: int) -> None:
        async with self._db.session() as session, session.begin():
            await self._validate_exists(session, scope, post_id)
            await repository.delete_by_ids(session, scope, [post_id], self._db.now(), operator)

    async def delete_post_list(self, scope: TenantScope, operator: int | None, ids: Sequence[int]) -> None:
        """PostServiceImpl#deletePostList：直接 deleteByIds，不存在的编号与 null 成员匹配不到行。"""
        async with self._db.session() as session, session.begin():
            await repository.delete_by_ids(session, scope, ids, self._db.now(), operator)

    async def _validate_for_create_or_update(
        self, session: AsyncSession, scope: TenantScope, post_id: int | None, name: str, code: str
    ) -> None:
        await self._validate_exists(session, scope, post_id)
        found = await repository.select_one(session, scope, post.c.name == name)
        if found is not None and (post_id is None or found["id"] != post_id):
            raise ServiceException.of(POST_NAME_DUPLICATE)
        found = await repository.select_one(session, scope, post.c.code == code)
        if found is not None and (post_id is None or found["id"] != post_id):
            raise ServiceException.of(POST_CODE_DUPLICATE)

    async def _validate_exists(self, session: AsyncSession, scope: TenantScope, post_id: int | None) -> None:
        if post_id is None:
            return
        if await repository.select_one(session, scope, post.c.id == post_id) is None:
            raise ServiceException.of(POST_NOT_FOUND)

    async def get_post(self, scope: TenantScope, post_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_one(session, scope, post.c.id == post_id)

    async def get_simple_post_list(self, scope: TenantScope) -> list[RowMapping]:
        """开启的岗位，按 sort 稳定排序。"""
        async with self._db.session() as session:
            rows = await repository.select_list_by_status(session, scope, STATUS_ENABLE)
        return sorted(rows, key=lambda row: row["sort"])

    async def get_post_page(
        self, scope: TenantScope, page: PageParam, code: str | None, name: str | None, status: int | None
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_page(session, scope, page, code, name, status)

    async def get_post_list(
        self, scope: TenantScope, ids: Sequence[int], session: AsyncSession | None = None
    ) -> list[RowMapping]:
        """PostServiceImpl#getPostList(ids)：按主键升序。"""
        if session is not None:
            return await repository.select_by_ids(session, scope, ids)
        async with self._db.session() as own:
            return await repository.select_by_ids(own, scope, ids)

    async def get_post_in(self, session: AsyncSession, scope: TenantScope, post_id: int) -> RowMapping | None:
        return await repository.select_one(session, scope, post.c.id == post_id)

    @staticmethod
    async def get_user_post_ids(session: AsyncSession, scope: TenantScope, user_id: int) -> list[int]:
        return await repository.select_user_post_ids(session, scope, user_id)

    async def insert_user_posts(
        self, session: AsyncSession, scope: TenantScope, operator: int | None, user_id: int, post_ids: Sequence[int]
    ) -> None:
        await repository.insert_user_posts(session, scope, user_id, post_ids, self._db.now(), operator)

    @staticmethod
    async def delete_user_posts(
        session: AsyncSession, scope: TenantScope, user_id: int, post_ids: Sequence[int] | None
    ) -> None:
        await repository.delete_user_posts(session, scope, user_id, post_ids)

    async def validate_post_list(self, session: AsyncSession, scope: TenantScope, ids: Sequence[int]) -> None:
        """PostServiceImpl#validatePostList：每个岗位存在且开启。"""
        found = {row["id"]: row for row in await repository.select_by_ids(session, scope, ids)}
        for post_id in ids:
            row = found.get(post_id)
            if row is None:
                raise ServiceException.of(POST_NOT_FOUND)
            if row["status"] != STATUS_ENABLE:
                raise ServiceException.of(POST_NOT_ENABLE, row["name"])
