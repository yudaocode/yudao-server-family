"""社交客户端与社交用户，对应 Java SocialClientServiceImpl（授权与客户端管理）、SocialUserServiceImpl（规则同 Go 参照
`internal/system/social`，与 Rust 一致）。平台请求在 `social/provider.py`。

与 Java 的差异见 python/AGENTS.md 第 13 节「社交登录的差异」：
- 凭据只取启用的社交客户端，不合并 yaml 的全局配置；
- 每次登录、绑定都校验并一次性消费 state、向平台换码，不按 type + code + state 复用历史社交用户；未绑定的社交登录留
  一条 10 分钟的接续记录，供随后的账号密码登录绑定；
- 不保存、不返回可复用的授权材料（令牌、授权码、state）；
- 绑定先在事务外向平台换码，再在一个事务里锁定被绑定的用户、保存社交用户、替换绑定。
"""

from __future__ import annotations

import enum
import hashlib
import json
import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.enums import STATUS_DISABLE, STATUS_ENABLE
from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database, auto_id
from app.framework.tenant import TenantScope
from app.system.enums import (
    SOCIAL_CLIENT_NOT_EXISTS,
    SOCIAL_CLIENT_UNIQUE,
    SOCIAL_USER_AUTH_FAILURE,
    SOCIAL_USER_NOT_FOUND,
    USER_IS_DISABLE,
    USER_NOT_EXISTS,
)
from app.system.models.tables import social_user_bind as bind_table
from app.system.social import repository
from app.system.social.provider import (
    AuthError,
    AuthorizeUnsupportedError,
    AuthUser,
    Credentials,
    SocialPlatform,
    Source,
    fit_column,
    prepare,
    raw_user_info_json,
    source_of,
)
from app.system.social.schemas import SocialClientSaveReqVO

logger = logging.getLogger(__name__)

# 社交用户各列的最大字符数（system_social_user）
NICKNAME_MAX_CHARS = 32
AVATAR_MAX_CHARS = 255
# 未绑定的社交登录留给「账号密码登录并绑定」的接续记录
CONTINUATION_TTL_SECONDS = 10 * 60
CONTINUATION_KEY_PREFIX = "social_auth_continuation:"


class BindPurpose(enum.Enum):
    """绑定的用途：账号密码登录时可以取用社交登录留下的接续记录；个人中心绑定只向平台换码。"""

    LOGIN = 1
    PROFILE = 2


def auth_failure(reason: str) -> ServiceException:
    return ServiceException.of(SOCIAL_USER_AUTH_FAILURE, reason)


def client_fingerprint(row: Mapping[Any, Any]) -> str:
    """社交客户端的凭据指纹：数据行编号与应用编号、密钥、agentId、公钥按长度前缀拼接后的 SHA-256。同一数据行原地换了
    凭据时随之改变，只改名称等其它列时不变；只存摘要，不存凭据本身。"""
    hasher = hashlib.sha256()
    for part in (
        str(row["id"]),
        row["client_id"],
        row["client_secret"],
        row["agent_id"] or "",
        row["public_key"] or "",
    ):
        data = part.encode("utf-8")
        hasher.update(len(data).to_bytes(8, "big"))
        hasher.update(data)
    return hasher.hexdigest()


def continuation_key(tenant_id: int, user_type: int, social_type: int, code: str, state: str) -> str:
    """按租户、用户类型、平台与授权码、state 的摘要区分（授权码与 state 不以明文出现在键里）。"""
    digest = hashlib.sha256((code + "\n" + state).encode("utf-8")).hexdigest()
    return f"{CONTINUATION_KEY_PREFIX}{tenant_id}:{user_type}:{social_type}:{digest}"


def state_binding(scope: TenantScope, user_type: int, social_type: int, client_id: int) -> str:
    """授权 state 绑定的上下文：租户、用户类型、平台与社交客户端。"""
    return f"{scope.tenant_id or 0}:{user_type}:{social_type}:{client_id}"


@dataclass(frozen=True)
class _BuiltRequest:
    """启用的社交客户端：平台、凭据、客户端编号与凭据指纹（接续记录按指纹核对）。"""

    source: Source
    credentials: Credentials
    redirect_uri: str
    client_id: int
    fingerprint: str


class SocialService:
    def __init__(self, database: Database, redis: Redis, platform: SocialPlatform) -> None:
        self._db = database
        self._redis = redis
        self._platform = platform

    # ========== 社交客户端 ==========

    async def create_social_client(self, scope: TenantScope, operator: int | None, req: SocialClientSaveReqVO) -> int:
        """校验同一用户类型、平台只有一个，再按请求照写（含 id）。"""
        assert req.social_type is not None and req.user_type is not None
        async with self._db.session() as session, session.begin():
            await _validate_client_unique(session, scope, None, req.user_type, req.social_type)
            values = {**_client_values(req), **auto_id(req.id)}
            return await repository.insert_client(session, scope, values, self._db.now(), operator)

    async def update_social_client(self, scope: TenantScope, operator: int | None, req: SocialClientSaveReqVO) -> None:
        """先校验存在（id 为 null 时查不到）与唯一，再只写非 null 的字段。"""
        assert req.social_type is not None and req.user_type is not None
        async with self._db.session() as session, session.begin():
            if req.id is None or await repository.select_client(session, scope, req.id) is None:
                raise ServiceException.of(SOCIAL_CLIENT_NOT_EXISTS)
            await _validate_client_unique(session, scope, req.id, req.user_type, req.social_type)
            values = {key: value for key, value in _client_values(req).items() if value is not None}
            await repository.update_client(session, scope, req.id, values, self._db.now(), operator)

    async def delete_social_client(self, scope: TenantScope, operator: int | None, client_id: int) -> None:
        async with self._db.session() as session, session.begin():
            if await repository.select_client(session, scope, client_id) is None:
                raise ServiceException.of(SOCIAL_CLIENT_NOT_EXISTS)
            await repository.delete_clients(session, scope, [client_id], self._db.now(), operator)

    async def delete_social_client_list(self, scope: TenantScope, operator: int | None, ids: Sequence[int]) -> None:
        """deleteByIds：不校验存在。"""
        async with self._db.session() as session, session.begin():
            await repository.delete_clients(session, scope, ids, self._db.now(), operator)

    async def get_social_client(self, scope: TenantScope, client_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_client(session, scope, client_id)

    async def get_social_client_page(
        self, scope: TenantScope, page: PageParam, filters: dict[str, Any]
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_client_page(session, scope, page, filters)

    # ========== 授权 ==========

    async def _build_auth_request(
        self, scope: TenantScope, social_type: int, user_type: int, redirect_uri: str | None
    ) -> _BuiltRequest:
        """Java buildAuthRequest：平台 → 本租户该用户类型的社交客户端（selectOne，须启用）→ 构造请求。凭据不完整、
        回调地址不合法等按授权失败返回。"""
        source = source_of(social_type)
        if source is None:
            raise auth_failure("社交平台未开启")
        async with self._db.session() as session:
            found = await repository.select_client_by_type(session, scope, social_type, user_type)
        if found is None or found["status"] != STATUS_ENABLE:
            raise auth_failure("社交平台未配置")
        credentials = Credentials(
            client_id=found["client_id"],
            client_secret=found["client_secret"],
            agent_id=found["agent_id"] or "",
            public_key=found["public_key"] or "",
        )
        try:
            source = prepare(social_type, credentials, redirect_uri)
        except AuthError as error:
            raise auth_failure(error.msg) from None
        return _BuiltRequest(source, credentials, redirect_uri or "", found["id"], client_fingerprint(found))

    async def get_authorize_url(self, scope: TenantScope, social_type: int, user_type: int, redirect_uri: str) -> str:
        """Java getAuthorizeUrl：state 为去掉连字符的 UUID，写入 Redis 24 小时。小程序没有授权地址，按系统异常。"""
        built = await self._build_auth_request(scope, social_type, user_type, redirect_uri)
        state = uuid.uuid4().hex
        binding = state_binding(scope, user_type, social_type, built.client_id)
        try:
            return await self._platform.authorize_url(
                built.source, built.credentials, built.redirect_uri, state, binding
            )
        except AuthorizeUnsupportedError:
            raise RuntimeError(
                f"{built.source.name} 不支持获取授权 url，请使用小程序内置函数 wx.login() 登录获取 code"
            ) from None
        except AuthError as error:
            raise auth_failure(error.msg) from None

    async def _get_auth_user(
        self, scope: TenantScope, user_type: int, social_type: int, built: _BuiltRequest, code: str, state: str
    ) -> AuthUser:
        """Java getAuthUser：失败报授权失败（JustAuth 文案）；没有用户标识报「未获取到用户标识」。运行日志不记 state
        与授权码。"""
        binding = state_binding(scope, user_type, social_type, built.client_id)
        try:
            user = await self._platform.login(built.source, built.credentials, built.redirect_uri, code, state, binding)
        except AuthError as error:
            # extra 的键不能与 LogRecord 的属性同名（msg、message 等），否则 logging 抛 KeyError
            logger.info(
                "[getAuthUser][请求社交平台]",
                extra={"socialType": social_type, "authCode": error.code, "authMsg": error.msg},
            )
            raise auth_failure(error.msg) from None
        logger.info("[getAuthUser][请求社交平台]", extra={"socialType": social_type, "authCode": 2000})
        if not user.uuid.strip():
            raise auth_failure("未获取到用户标识")
        return user

    # ========== 社交用户 ==========

    async def get_social_user(self, scope: TenantScope, social_user_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_user(session, scope, social_user_id)

    async def get_social_user_page(
        self,
        scope: TenantScope,
        page: PageParam,
        social_type: int | None,
        nickname: str | None,
        openid: str | None,
        create_time: tuple[datetime | None, datetime | None],
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_user_page(session, scope, page, social_type, nickname, openid, create_time)

    async def _save_social_user(
        self, session: AsyncSession, scope: TenantScope, social_type: int, user: AuthUser, operator: int | None
    ) -> RowMapping:
        """Java authSocialUser 的保存部分：按 type + openid（selectOne）更新，否则插入。不保存可复用的授权材料：token
        为 NULL、code 为空串、state 为 NULL，原始数据去掉凭据字段；昵称、头像超过列宽时截断，昵称为空时插入空串
        （Java 写库失败）。"""
        raw_token = fit_column(user.token.raw_token_json())
        raw_user = raw_user_info_json(user.raw_user_info)
        nickname = None if user.nickname is None else user.nickname[:NICKNAME_MAX_CHARS]
        avatar = None if user.avatar is None else user.avatar[:AVATAR_MAX_CHARS]
        now = self._db.now()
        existing = await repository.select_user_by_type_and_openid(session, scope, social_type, user.uuid)
        if existing is not None:
            social_user_id: int = existing["id"]
            values: dict[str, Any] = {
                "type": social_type,
                "code": "",
                "state": None,
                "token": None,
                "openid": user.uuid,
                "raw_token_info": raw_token,
                "raw_user_info": raw_user,
            }
            if nickname is not None:
                values["nickname"] = nickname
            if avatar is not None:
                values["avatar"] = avatar
            await repository.update_user(session, scope, social_user_id, values, now, operator)
        else:
            values = {
                "type": social_type,
                "openid": user.uuid,
                "token": None,
                "raw_token_info": raw_token,
                "nickname": nickname or "",
                "avatar": avatar,
                "raw_user_info": raw_user,
                "code": "",
                "state": None,
            }
            social_user_id = await repository.insert_user(session, scope, values, now, operator)
        saved = await repository.select_user(session, scope, social_user_id)
        if saved is None:
            raise RuntimeError("社交用户不能为空")
        return saved

    async def get_social_user_by_code(
        self, scope: TenantScope, user_type: int, social_type: int, code: str, state: str
    ) -> int | None:
        """Java getSocialUserByCode（社交登录）：校验并消费 state、向平台换取用户并保存，再查绑定的用户编号（没有绑定时
        为 None）。未绑定时写一条 10 分钟的接续记录，供随后带同一 code、state 的账号密码登录在密码通过后取用。"""
        built = await self._build_auth_request(scope, social_type, user_type, None)
        user = await self._get_auth_user(scope, user_type, social_type, built, code, state)
        async with self._db.session() as session, session.begin():
            saved = await self._save_social_user(session, scope, social_type, user, None)
        async with self._db.session() as session:
            bind = await repository.select_bind(session, scope, user_type, saved["id"])
        if bind is not None:
            return int(bind["user_id"])
        record = json.dumps(
            {"socialUserId": saved["id"], "clientFingerprint": built.fingerprint}, separators=(",", ":")
        )
        key = continuation_key(scope.insert_id(), user_type, social_type, code, state)
        await self._redis.set(key, record, ex=CONTINUATION_TTL_SECONDS)
        return None

    async def bind_social_user(
        self,
        scope: TenantScope,
        user_id: int,
        user_type: int,
        social_type: int,
        code: str,
        state: str,
        operator: int | None,
        purpose: BindPurpose,
    ) -> str:
        """Java bindSocialUser：取得社交用户后，在一个事务里锁定被绑定的用户（本租户、未删除、未禁用）、保存社交用户、
        删除该社交用户已有的绑定与该用户在同一平台的绑定，再插入新绑定。平台请求在事务外。返回 openid。"""
        built = await self._build_auth_request(scope, social_type, user_type, None)
        continued_id: int | None = None
        if purpose is BindPurpose.LOGIN:
            key = continuation_key(scope.insert_id(), user_type, social_type, code, state)
            value = await self._redis.getdel(key)
            if value is not None:
                record = json.loads(value)
                if record["clientFingerprint"] != built.fingerprint:
                    raise auth_failure("社交平台配置已变更，请重新授权")
                continued_id = int(record["socialUserId"])
        fetched: AuthUser | None = None
        if continued_id is None:
            fetched = await self._get_auth_user(scope, user_type, social_type, built, code, state)
        async with self._db.session() as session, session.begin():
            user = await repository.lock_user(session, scope, user_id)
            if user is None:
                raise ServiceException.of(USER_NOT_EXISTS)
            if user["status"] == STATUS_DISABLE:
                raise ServiceException.of(USER_IS_DISABLE, user["nickname"])
            if continued_id is not None:
                social_user = await repository.select_user(session, scope, continued_id, lock=True)
                if social_user is None:
                    raise auth_failure("社交用户不存在，请重新授权")
            else:
                assert fetched is not None
                social_user = await self._save_social_user(session, scope, social_type, fetched, operator)
            await repository.delete_binds(
                session,
                scope,
                bind_table.c.user_type == user_type,
                bind_table.c.social_user_id == social_user["id"],
            )
            await repository.delete_binds(
                session,
                scope,
                bind_table.c.user_type == user_type,
                bind_table.c.user_id == user_id,
                bind_table.c.social_type == social_user["type"],
            )
            await repository.insert_bind(
                session,
                scope,
                {
                    "user_id": user_id,
                    "user_type": user_type,
                    "social_type": social_user["type"],
                    "social_user_id": social_user["id"],
                },
                self._db.now(),
                operator,
            )
            openid: str = social_user["openid"]
        return openid

    async def unbind_social_user(
        self, scope: TenantScope, user_id: int, user_type: int, social_type: int | None, openid: str | None
    ) -> None:
        """Java unbindSocialUser：按 type + openid 找社交用户（selectOne），找不到报 1_002_018_001；删除本人在该平台的
        全部绑定（同 Java）。type 或 openid 为 null 时同样找不到。"""
        if social_type is None or openid is None:
            raise ServiceException.of(SOCIAL_USER_NOT_FOUND)
        async with self._db.session() as session, session.begin():
            found = await repository.select_user_by_type_and_openid(session, scope, social_type, openid)
            if found is None:
                raise ServiceException.of(SOCIAL_USER_NOT_FOUND)
            await repository.delete_binds(
                session,
                scope,
                bind_table.c.user_type == user_type,
                bind_table.c.user_id == user_id,
                bind_table.c.social_type == found["type"],
            )

    async def get_social_user_list(self, scope: TenantScope, user_id: int, user_type: int) -> list[RowMapping]:
        """Java getSocialUserList：用户的绑定 → 社交用户（按编号升序）。"""
        async with self._db.session() as session:
            ids = await repository.select_bound_social_user_ids(session, scope, user_id, user_type)
            return await repository.select_users_by_ids(session, scope, ids)


def _client_values(req: SocialClientSaveReqVO) -> dict[str, Any]:
    return {
        "name": req.name,
        "social_type": req.social_type,
        "user_type": req.user_type,
        "client_id": req.client_id,
        "client_secret": req.client_secret,
        "agent_id": req.agent_id,
        "public_key": req.public_key,
        "status": req.status,
    }


async def _validate_client_unique(
    session: AsyncSession, scope: TenantScope, client_id: int | None, user_type: int, social_type: int
) -> None:
    """SocialClientServiceImpl#validateSocialClientUnique：同租户、同用户类型、同平台已有另一条即报错（selectOne，
    多于一行按系统异常）。"""
    found = await repository.select_client_by_type(session, scope, social_type, user_type)
    if found is not None and (client_id is None or found["id"] != client_id):
        raise ServiceException.of(SOCIAL_CLIENT_UNIQUE)
