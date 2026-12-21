"""字典类型与字典数据，对应 Java DictTypeServiceImpl、DictDataServiceImpl。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.enums import STATUS_ENABLE
from app.framework.common.exception import ServiceException, invalid_param
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database, auto_id, eq_if_present
from app.framework.dict import DictData
from app.system.dict import repository
from app.system.dict.schemas import DictDataSaveReqVO, DictTypeSaveReqVO
from app.system.enums import (
    DICT_DATA_NOT_EXISTS,
    DICT_DATA_VALUE_DUPLICATE,
    DICT_TYPE_HAS_CHILDREN,
    DICT_TYPE_NAME_DUPLICATE,
    DICT_TYPE_NOT_ENABLE,
    DICT_TYPE_NOT_EXISTS,
    DICT_TYPE_TYPE_DUPLICATE,
)
from app.system.models.tables import dict_data, dict_type


class SelectByIdsEmptyError(RuntimeError):
    """selectByIds 传入空集合时 MyBatis 生成 `IN ()` 报 SQL 语法错误（系统异常）。"""


def utf16_key(value: str) -> bytes:
    """Java String#compareTo 按 UTF-16 码元比较；UTF-16BE 字节序与之一致。"""
    return value.encode("utf-16-be", "surrogatepass")


class DictService:
    def __init__(self, database: Database) -> None:
        self._db = database

    # ========== 字典类型 ==========

    async def create_dict_type(self, operator: int | None, req: DictTypeSaveReqVO) -> int:
        assert req.name is not None and req.type is not None and req.status is not None
        async with self._db.session() as session, session.begin():
            await self._validate_type_name_unique(session, None, req.name)
            await self._validate_type_unique(session, None, req.type)
            values: dict[str, Any] = {
                "name": req.name,
                "type": req.type,
                "status": req.status,
                # LocalDateTimeUtils.EMPTY（1970-01-01 00:00:00，服务端时区）
                "deleted_time": datetime(1970, 1, 1, tzinfo=self._db.time_zone),
            }
            if req.remark is not None:
                values["remark"] = req.remark
            values |= auto_id(req.id)
            return await repository.insert_row(session, dict_type, values, self._db.now(), operator)

    async def update_dict_type(self, operator: int | None, req: DictTypeSaveReqVO) -> None:
        assert req.name is not None and req.type is not None and req.status is not None
        async with self._db.session() as session, session.begin():
            if req.id is not None and await repository.select_one(session, dict_type, dict_type.c.id == req.id) is None:
                raise ServiceException.of(DICT_TYPE_NOT_EXISTS)
            await self._validate_type_name_unique(session, req.id, req.name)
            await self._validate_type_unique(session, req.id, req.type)
            if req.id is None:
                return
            values: dict[str, Any] = {"name": req.name, "type": req.type, "status": req.status}
            if req.remark is not None:
                values["remark"] = req.remark
            await repository.update_by_id(session, dict_type, req.id, values, self._db.now(), operator)

    async def delete_dict_type(self, type_id: int) -> None:
        async with self._db.session() as session, session.begin():
            found = await repository.select_one(session, dict_type, dict_type.c.id == type_id)
            if found is None:
                raise ServiceException.of(DICT_TYPE_NOT_EXISTS)
            if await repository.count_data_by_type(session, found["type"]) > 0:
                raise ServiceException.of(DICT_TYPE_HAS_CHILDREN)
            await repository.update_type_to_delete(session, type_id, self._db.now())

    async def delete_dict_type_list(self, ids: Sequence[int], empty: bool) -> None:
        """DictTypeServiceImpl#deleteDictTypeList：先 selectByIds（空集合报系统异常），有字典数据时报错，再逐个
        updateToDelete（null 成员按 id = NULL 匹配不到行）。"""
        if empty:
            raise SelectByIdsEmptyError("DictTypeServiceImpl#deleteDictTypeList selectByIds 空集合")
        async with self._db.session() as session, session.begin():
            types = await repository.select_list(session, dict_type, dict_type.c.id.in_(list(ids))) if ids else []
            for item in types:
                if await repository.count_data_by_type(session, item["type"]) > 0:
                    raise ServiceException.of(DICT_TYPE_HAS_CHILDREN)
            now = self._db.now()
            for type_id in ids:
                await repository.update_type_to_delete(session, type_id, now)

    async def _validate_type_name_unique(self, session: AsyncSession, type_id: int | None, name: str) -> None:
        found = await repository.select_one(session, dict_type, dict_type.c.name == name)
        if found is not None and (type_id is None or found["id"] != type_id):
            raise ServiceException.of(DICT_TYPE_NAME_DUPLICATE)

    async def _validate_type_unique(self, session: AsyncSession, type_id: int | None, type_: str) -> None:
        if type_ == "":
            return
        found = await repository.select_one(session, dict_type, dict_type.c.type == type_)
        if found is not None and (type_id is None or found["id"] != type_id):
            raise ServiceException.of(DICT_TYPE_TYPE_DUPLICATE)

    async def get_dict_type(self, type_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_one(session, dict_type, dict_type.c.id == type_id)

    async def get_dict_type_list(self) -> list[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_list(session, dict_type)

    async def get_dict_type_page(
        self,
        page: PageParam,
        name: str | None,
        type_: str | None,
        status: int | None,
        create_time: tuple[datetime | None, datetime | None],
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_type_page(session, page, name, type_, status, create_time)

    # ========== 字典数据 ==========

    async def create_dict_data(self, operator: int | None, req: DictDataSaveReqVO) -> int:
        assert req.sort is not None and req.label is not None and req.value is not None
        assert req.dict_type is not None and req.status is not None
        async with self._db.session() as session, session.begin():
            await self._validate_type_exists(session, req.dict_type)
            await self._validate_value_unique(session, None, req.dict_type, req.value)
            values: dict[str, Any] = {
                "sort": req.sort,
                "label": req.label,
                "value": req.value,
                "dict_type": req.dict_type,
                "status": req.status,
                "color_type": req.color_type,
                "css_class": req.css_class,
                "remark": req.remark,
            }
            values = {key: value for key, value in values.items() if value is not None} | auto_id(req.id)
            return await repository.insert_row(session, dict_data, values, self._db.now(), operator)

    async def update_dict_data(self, operator: int | None, req: DictDataSaveReqVO) -> None:
        """updateById：css_class 为 FieldStrategy.ALWAYS，null 也写入；其余只写非 null。"""
        assert req.sort is not None and req.label is not None and req.value is not None
        assert req.dict_type is not None and req.status is not None
        async with self._db.session() as session, session.begin():
            if req.id is not None and await repository.select_one(session, dict_data, dict_data.c.id == req.id) is None:
                raise ServiceException.of(DICT_DATA_NOT_EXISTS)
            await self._validate_type_exists(session, req.dict_type)
            await self._validate_value_unique(session, req.id, req.dict_type, req.value)
            if req.id is None:
                return
            values: dict[str, Any] = {
                "sort": req.sort,
                "label": req.label,
                "value": req.value,
                "dict_type": req.dict_type,
                "status": req.status,
                "css_class": req.css_class,
            }
            if req.color_type is not None:
                values["color_type"] = req.color_type
            if req.remark is not None:
                values["remark"] = req.remark
            await repository.update_by_id(session, dict_data, req.id, values, self._db.now(), operator)

    async def delete_dict_data(self, operator: int | None, data_id: int) -> None:
        async with self._db.session() as session, session.begin():
            if await repository.select_one(session, dict_data, dict_data.c.id == data_id) is None:
                raise ServiceException.of(DICT_DATA_NOT_EXISTS)
            await repository.delete_data_by_ids(session, [data_id], self._db.now(), operator)

    async def delete_dict_data_list(self, operator: int | None, ids: Sequence[int]) -> None:
        """DictDataServiceImpl#deleteDictDataList：直接 deleteByIds，null 成员匹配不到行。"""
        async with self._db.session() as session, session.begin():
            await repository.delete_data_by_ids(session, ids, self._db.now(), operator)

    async def _validate_type_exists(self, session: AsyncSession, type_: str) -> None:
        found = await repository.select_one(session, dict_type, dict_type.c.type == type_)
        if found is None:
            raise ServiceException.of(DICT_TYPE_NOT_EXISTS)
        if found["status"] != STATUS_ENABLE:
            raise ServiceException.of(DICT_TYPE_NOT_ENABLE)

    async def _validate_value_unique(self, session: AsyncSession, data_id: int | None, type_: str, value: str) -> None:
        found = await repository.select_one(
            session, dict_data, dict_data.c.dict_type == type_, dict_data.c.value == value
        )
        if found is not None and (data_id is None or found["id"] != data_id):
            raise ServiceException.of(DICT_DATA_VALUE_DUPLICATE)

    async def get_dict_data(self, data_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_one(session, dict_data, dict_data.c.id == data_id)

    async def get_enabled_dict_data_list(self, type_: str | None = None) -> list[RowMapping]:
        """DictDataServiceImpl#getDictDataList(status, dictType)：按 dictType、sort 稳定排序。"""
        async with self._db.session() as session:
            rows = await repository.select_list(
                session, dict_data, dict_data.c.status == STATUS_ENABLE, eq_if_present(dict_data.c.dict_type, type_)
            )
        return sorted(rows, key=lambda row: (utf16_key(row["dict_type"]), row["sort"]))

    async def get_dict_data_page(
        self, page: PageParam, label: str | None, type_: str | None, status: int | None
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_data_page(session, page, label, type_, status)

    # ========== 供其它模块使用（DictFrameworkUtils，不缓存） ==========

    @staticmethod
    async def _data_list_by_type(session: AsyncSession, type_: str) -> list[RowMapping]:
        """DictDataServiceImpl#getDictDataListByDictType：该类型全部状态的数据，按 sort 稳定排序。"""
        rows = await repository.select_list(session, dict_data, dict_data.c.dict_type == type_)
        return sorted(rows, key=lambda row: row["sort"])

    async def validate_in_dict(self, type_: str, value: int | None, message: str = "") -> None:
        """`@InDict(type)`：值为 None 时通过；与该类型任一字典值忽略大小写相等时通过；否则 400「请求参数不正确:必须在
        指定范围 [v1, v2]」（message 可覆盖默认文案，其中的 {value} 换成值列表）。"""
        if value is None:
            return
        async with self._db.session() as session:
            rows = await self._data_list_by_type(session, type_)
        text = str(value)
        values: list[str] = []
        for row in rows:
            if row["value"].lower() == text.lower():
                return
            values.append(row["value"])
        template = message or "必须在指定范围 {value}"
        raise invalid_param(template.replace("{value}", "[" + ", ".join(values) + "]"))

    async def get_dict_data_list(self, dict_type: str) -> list[DictData]:
        """DictDataCommonApi#getDictDataList（framework `DictApi`，Excel 的字典列经它取数）：该类型全部状态的数据，按
        sort 稳定排序。"""
        async with self._db.session() as session:
            rows = await self._data_list_by_type(session, dict_type)
        return [DictData(value=row["value"], label=row["label"]) for row in rows]

    async def parse_dict_data_label(self, session: AsyncSession, type_: str, value: str) -> str | None:
        """DictFrameworkUtils#parseDictDataLabel：找不到时为 None。session 为调用方正在使用的连接。"""
        for row in await self._data_list_by_type(session, type_):
            if row["value"] == value:
                label: str = row["label"]
                return label
        return None
