"""OAuth2 客户端，对应 Java OAuth2ClientServiceImpl：登录与刷新时的客户端校验（validOAuthClientFromCache，只用到存在与
启用），以及管理后台的增删改查。

system_oauth2_client 是 @TenantIgnore 的表。与 Java 的差异：Java 按 oauth_client 缓存客户端（写入时清空整个缓存），
这里每次查库。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import RowMapping, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.apilog.json_sanitize import quote_json
from app.framework.common.enums import STATUS_DISABLE
from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database, TooManyResultsError, auto_id, not_deleted
from app.system.enums import OAUTH2_CLIENT_DISABLE, OAUTH2_CLIENT_EXISTS, OAUTH2_CLIENT_NOT_EXISTS
from app.system.models.tables import oauth2_client
from app.system.oauth2 import client_repository as repository
from app.system.oauth2.schemas import LIST_FIELDS, OAuth2ClientSaveReqVO


def encode_list(values: Sequence[str | None] | None) -> str | None:
    """JacksonTypeHandler 写 `List<String>`：null 为 NULL，否则写成 Jackson 数组（null 成员写 null，字符串按 Jackson
    转义）。"""
    if values is None:
        return None
    return "[" + ",".join("null" if item is None else quote_json(item) for item in values) + "]"


class OAuth2ClientService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def valid_oauth_client(self, client_id: str, session: AsyncSession | None = None) -> RowMapping:
        """client_id 只有普通索引：多于一行未删除的同名客户端时按系统异常（Java OAuth2ClientMapper#selectByClientId
        走 MyBatis-Plus selectOne，抛 TooManyResultsException），不任取一行签发。

        session 为调用方的事务时在同一连接上查询（连接池只有一条连接时也不会互相等待）；为 None 时从连接池取。"""
        stmt = (
            select(oauth2_client)
            .where(not_deleted(oauth2_client), oauth2_client.c.client_id == client_id)
            .order_by(oauth2_client.c.id)
            .limit(2)
        )
        if session is not None:
            rows = (await session.execute(stmt)).mappings().all()
        else:
            async with self._db.session() as own:
                rows = (await own.execute(stmt)).mappings().all()
        if len(rows) > 1:
            raise TooManyResultsError("OAuth2 客户端编号对应多条未删除的记录")
        row = rows[0] if rows else None
        if row is None:
            raise ServiceException.of(OAUTH2_CLIENT_NOT_EXISTS)
        if row["status"] == STATUS_DISABLE:
            raise ServiceException.of(OAUTH2_CLIENT_DISABLE)
        return row

    async def create_oauth2_client(self, operator: int | None, req: OAuth2ClientSaveReqVO) -> int:
        """先查 client_id 是否已被占用，再按请求的字段照写（BeanUtils 同名复制，含 id）。"""
        assert req.client_id is not None
        async with self._db.session() as session, session.begin():
            await _validate_client_id_exists(session, None, req.client_id)
            values = {**_values(req), **auto_id(req.id)}
            return await repository.insert_client(session, values, self._db.now(), operator)

    async def update_oauth2_client(self, operator: int | None, req: OAuth2ClientSaveReqVO) -> None:
        """先校验存在（id 为 null 时同样不存在），再校验 client_id 没被别的客户端占用；updateById 只写非 null 的字段
        （列表为 null 时不改，空数组写 `[]`）。"""
        assert req.client_id is not None
        async with self._db.session() as session, session.begin():
            if req.id is None or await repository.select_by_id(session, req.id) is None:
                raise ServiceException.of(OAUTH2_CLIENT_NOT_EXISTS)
            await _validate_client_id_exists(session, req.id, req.client_id)
            values = {key: value for key, value in _values(req).items() if value is not None}
            await repository.update_by_id(session, req.id, values, self._db.now(), operator)

    async def delete_oauth2_client(self, operator: int | None, client_id: int) -> None:
        """先校验存在，逻辑删除同时写 updater、update_time。"""
        async with self._db.session() as session, session.begin():
            if await repository.select_by_id(session, client_id) is None:
                raise ServiceException.of(OAUTH2_CLIENT_NOT_EXISTS)
            await repository.delete_by_ids(session, [client_id], self._db.now(), operator)

    async def delete_oauth2_client_list(self, operator: int | None, ids: Sequence[int]) -> None:
        """deleteByIds：不校验存在，null 成员匹配不到行，空集合不执行。"""
        async with self._db.session() as session, session.begin():
            await repository.delete_by_ids(session, ids, self._db.now(), operator)

    async def get_oauth2_client(self, client_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_by_id(session, client_id)

    async def get_oauth2_client_page(
        self, page: PageParam, name: str | None, status: int | None
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_page(session, page, name, status)


def _values(req: OAuth2ClientSaveReqVO) -> dict[str, Any]:
    """请求字段到列（id 除外）。列表按 JacksonTypeHandler 写成 JSON 数组，null 仍为 None。"""
    values: dict[str, Any] = {
        "client_id": req.client_id,
        "secret": req.secret,
        "name": req.name,
        "logo": req.logo,
        "description": req.description,
        "status": req.status,
        "access_token_validity_seconds": req.access_token_validity_seconds,
        "refresh_token_validity_seconds": req.refresh_token_validity_seconds,
        "additional_information": req.additional_information,
    }
    for field in LIST_FIELDS:
        values[field] = encode_list(getattr(req, field))
    return values


async def _validate_client_id_exists(session: AsyncSession, client_id: int | None, value: str) -> None:
    """OAuth2ClientServiceImpl#validateClientIdExists：selectByClientId 查到另一条（新建时查到任何一条）即报编号
    已存在。"""
    found = await repository.select_by_client_id(session, value)
    if found is not None and (client_id is None or found["id"] != client_id):
        raise ServiceException.of(OAUTH2_CLIENT_EXISTS)
