"""参数配置，对应 Java ConfigServiceImpl。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database
from app.infra.config import repository
from app.infra.config.schemas import ConfigSaveReqVO
from app.infra.error_code import (
    CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE,
    CONFIG_KEY_DUPLICATE,
    CONFIG_NOT_EXISTS,
    CONFIG_TYPE_CUSTOM,
    CONFIG_TYPE_SYSTEM,
)
from app.infra.models.tables import config


class SelectByIdsEmptyError(RuntimeError):
    """selectByIds 传入空集合时 MyBatis 生成 `IN ()` 报 SQL 语法错误（系统异常）。"""


class ConfigService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def create_config(self, operator: int | None, req: ConfigSaveReqVO) -> int:
        """ConfigConvert 同名映射 id：请求里带 id 时 MyBatis-Plus 照写该列（主键冲突按系统异常；为 0 时 MySQL
        照常自增，返回生成的编号）。"""
        assert req.category is not None and req.name is not None and req.key is not None
        assert req.value is not None and req.visible is not None
        async with self._db.session() as session, session.begin():
            await self._validate_key_unique(session, None, req.key)
            values: dict[str, Any] = {
                "category": req.category,
                "type": CONFIG_TYPE_CUSTOM,
                "name": req.name,
                "config_key": req.key,
                "value": req.value,
                "visible": req.visible,
            }
            if req.id is not None:
                values["id"] = req.id
            if req.remark is not None:
                values["remark"] = req.remark
            return await repository.insert_config(session, values, self._db.now(), operator)

    async def update_config(self, operator: int | None, req: ConfigSaveReqVO) -> None:
        assert req.category is not None and req.name is not None and req.key is not None
        assert req.value is not None and req.visible is not None
        async with self._db.session() as session, session.begin():
            await self._validate_exists(session, req.id)
            await self._validate_key_unique(session, req.id, req.key)
            if req.id is None:
                return
            values: dict[str, Any] = {
                "category": req.category,
                "name": req.name,
                "config_key": req.key,
                "value": req.value,
                "visible": req.visible,
            }
            if req.remark is not None:
                values["remark"] = req.remark
            await repository.update_by_id(session, req.id, values, self._db.now(), operator)

    async def delete_config(self, operator: int | None, config_id: int) -> None:
        async with self._db.session() as session, session.begin():
            found = await self._validate_exists(session, config_id)
            assert found is not None
            if found["type"] == CONFIG_TYPE_SYSTEM:
                raise ServiceException.of(CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE)
            await repository.delete_by_ids(session, [config_id], self._db.now(), operator)

    async def delete_config_list(self, operator: int | None, ids: Sequence[int], empty: bool) -> None:
        """ConfigServiceImpl#deleteConfigList：先 selectByIds（空集合报系统异常），含系统内置时报错，再 deleteByIds
        （null 成员匹配不到行）。"""
        if empty:
            raise SelectByIdsEmptyError("ConfigServiceImpl#deleteConfigList selectByIds 空集合")
        async with self._db.session() as session, session.begin():
            for row in await repository.select_by_ids(session, ids):
                if row["type"] == CONFIG_TYPE_SYSTEM:
                    raise ServiceException.of(CONFIG_CAN_NOT_DELETE_SYSTEM_TYPE)
            await repository.delete_by_ids(session, ids, self._db.now(), operator)

    async def _validate_exists(self, session: AsyncSession, config_id: int | None) -> RowMapping | None:
        if config_id is None:
            return None
        found = await repository.select_first(session, config.c.id == config_id)
        if found is None:
            raise ServiceException.of(CONFIG_NOT_EXISTS)
        return found

    async def _validate_key_unique(self, session: AsyncSession, config_id: int | None, key: str) -> None:
        """ConfigServiceImpl#validateConfigKeyUnique：selectByKey 是 selectOne，同 key 多行时按系统异常。"""
        found = await repository.select_by_key(session, key)
        if found is not None and (config_id is None or found["id"] != config_id):
            raise ServiceException.of(CONFIG_KEY_DUPLICATE)

    async def get_config(self, config_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_first(session, config.c.id == config_id)

    async def get_config_by_key(self, key: str) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_by_key(session, key)

    async def get_config_page(
        self,
        page: PageParam,
        name: str | None,
        key: str | None,
        type_: int | None,
        create_time: tuple[datetime | None, datetime | None],
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_page(session, page, name, key, type_, create_time)
