"""访问令牌与刷新令牌，对应 Java OAuth2TokenServiceImpl、OAuth2AccessTokenRedisDAO。

令牌校验以数据库为准（每次查库）；Redis 的 `oauth2_access_token:{token}` 只按 Java 格式写入和删除，供同库运行的
Java 实例读取，吊销提交后立即生效。

租户语义（与 Rust、Go 收敛的结果一致，见 rust/AGENTS.md 第 9 节）：
- 按令牌值识别（鉴权、刷新时查找刷新令牌）是全局查询，识别出的令牌归属由安全守卫与请求租户比对（不一致 403）；
- 刷新、登出只在令牌所属租户与请求租户一致时进行：刷新报 400「无效的刷新令牌」，登出什么都不做；
- 锁序统一为「用户行 → 刷新令牌行 → 访问令牌行」：签发先 FOR SHARE 锁用户行并复核启用（登录时同一事务里先由
  更新登录信息以排他锁锁住用户行，避免共享锁升级排他锁的死锁），刷新再 FOR UPDATE
  锁刷新令牌行；登出先锁刷新令牌行，再加锁读取并删除该组访问令牌；
- 提交后的 Redis 写入、删除是可恢复的副作用：失败只记日志，不把已提交的结果报成失败；经 framework.tasks 的
  PostCommitTasks 执行，不随请求取消，停机时有界地等它们结束。
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.enums import STATUS_ENABLE, USER_TYPE_ADMIN
from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database
from app.framework.security import LoginUser
from app.framework.tasks import PostCommitTasks
from app.framework.tenant import TenantScope
from app.framework.web.encoding import dumps
from app.system.enums import AUTH_LOGIN_USER_DISABLED
from app.system.oauth2 import token_repository as repository
from app.system.oauth2.client_service import OAuth2ClientService
from app.system.oauth2.token_repository import GLOBAL_LOOKUP, AccessTokenPageFilter
from app.system.user.service import AdminUserService

logger = logging.getLogger(__name__)

REDIS_KEY_PREFIX = "oauth2_access_token:"

# Java REMOVE_ADMIN_USER_TOKENS_BATCH_SIZE
REMOVE_ADMIN_USER_TOKENS_BATCH_SIZE = 500


def invalid_refresh_token() -> ServiceException:
    return ServiceException(400, "无效的刷新令牌")


def refresh_client_mismatch() -> ServiceException:
    return ServiceException(400, "刷新令牌的客户端编号不正确")


def refresh_expired() -> ServiceException:
    return ServiceException(401, "刷新令牌已过期")


def access_not_found() -> ServiceException:
    return ServiceException(401, "访问令牌不存在")


def access_expired() -> ServiceException:
    return ServiceException(401, "访问令牌已过期")


def generate_token() -> str:
    """IdUtil.fastSimpleUUID()：随机 UUID 去掉横线，32 位小写十六进制。"""
    return uuid.uuid4().hex


@dataclass(frozen=True, slots=True)
class AccessToken:
    id: int
    access_token: str
    refresh_token: str
    user_id: int
    user_type: int
    user_info: str
    client_id: str
    scopes: str | None
    expires_time: datetime
    tenant_id: int

    @classmethod
    def of_row(cls, row: RowMapping) -> AccessToken:
        return cls(
            id=row["id"],
            access_token=row["access_token"],
            refresh_token=row["refresh_token"],
            user_id=row["user_id"],
            user_type=row["user_type"],
            user_info=row["user_info"],
            client_id=row["client_id"],
            scopes=row["scopes"],
            expires_time=row["expires_time"],
            tenant_id=row["tenant_id"],
        )


class OAuth2TokenService:
    def __init__(self, database: Database, redis: Redis, users: AdminUserService, clients: OAuth2ClientService) -> None:
        self._db = database
        self._redis = redis
        self._users = users
        self._clients = clients
        self.post_commit = PostCommitTasks()

    def _expired(self, expires_time: datetime) -> bool:
        return self._db.now() > expires_time

    async def _build_user_info(self, session: AsyncSession | None, tenant_id: int, user_id: int, user_type: int) -> str:
        """Java buildUserInfo：管理员为 {nickname, deptId}（deptId 为字符串），其它用户类型为空对象。"""
        if user_id <= 0 or user_type != USER_TYPE_ADMIN:
            return "{}"
        user = await self._users.get_user(TenantScope.of(tenant_id), user_id, session)
        if user is None:
            raise RuntimeError("构建令牌用户信息时用户不存在")
        dept_id = None if user["dept_id"] is None else str(user["dept_id"])
        return json.dumps({"nickname": user["nickname"], "deptId": dept_id}, ensure_ascii=False, separators=(",", ":"))

    async def _lock_active_user(self, session: AsyncSession, scope: TenantScope, user_id: int, user_type: int) -> bool:
        """签发前在事务里锁住用户行并复核状态（只对管理员）；用户已删除或停用时返回 False。"""
        if user_type != USER_TYPE_ADMIN:
            return True
        user = await self._users.lock_for_token(session, scope, user_id)
        return user is not None and user["status"] == STATUS_ENABLE

    async def issue_access_token(
        self,
        session: AsyncSession,
        scope: TenantScope,
        user_id: int,
        user_type: int,
        client_id: str,
        operator: int | None,
    ) -> AccessToken:
        """Java createAccessToken，在调用方的事务里签发：校验客户端，锁住用户行复核状态（与并发的禁用、删除串行；
        此时用户已被禁用则返回「登录失败，账号被禁用」），再插入刷新令牌和访问令牌。调用方提交后须调用 publish
        写缓存。"""
        client = await self._clients.valid_oauth_client(client_id, session)
        tenant_id = scope.insert_id()
        if not await self._lock_active_user(session, scope, user_id, user_type):
            raise ServiceException.of(AUTH_LOGIN_USER_DISABLED)
        now = self._db.now()
        refresh = {
            "user_id": user_id,
            "refresh_token": generate_token(),
            "user_type": user_type,
            "client_id": client["client_id"],
            "expires_time": now + timedelta(seconds=client["refresh_token_validity_seconds"]),
            "tenant_id": tenant_id,
        }
        await repository.insert_refresh_token(session, refresh, now, operator)
        return await self._insert_access_token(session, refresh, None, client, operator)

    async def publish(self, token: AccessToken) -> None:
        """签发的事务提交之后写 Redis 缓存。"""
        await self._after_commit(self._cache_access_token(token))

    async def _insert_access_token(
        self,
        session: AsyncSession,
        refresh: dict[str, Any] | RowMapping,
        scopes: str | None,
        client: RowMapping,
        operator: int | None,
    ) -> AccessToken:
        info = await self._build_user_info(session, refresh["tenant_id"], refresh["user_id"], refresh["user_type"])
        now = self._db.now()
        values: dict[str, Any] = {
            "user_id": refresh["user_id"],
            "user_type": refresh["user_type"],
            "user_info": info,
            "access_token": generate_token(),
            "refresh_token": refresh["refresh_token"],
            "client_id": client["client_id"],
            "expires_time": now + timedelta(seconds=client["access_token_validity_seconds"]),
            "tenant_id": refresh["tenant_id"],
        }
        if scopes is not None:
            values["scopes"] = scopes
        token_id = await repository.insert_access_token(session, values, now, operator)
        return AccessToken(
            id=token_id,
            access_token=values["access_token"],
            refresh_token=values["refresh_token"],
            user_id=values["user_id"],
            user_type=values["user_type"],
            user_info=info,
            client_id=values["client_id"],
            scopes=scopes,
            expires_time=values["expires_time"],
            tenant_id=values["tenant_id"],
        )

    async def refresh_access_token(
        self, scope: TenantScope, refresh_token: str, client_id: str, operator: int | None
    ) -> AccessToken:
        """Java refreshAccessToken：不轮换刷新令牌、不删旧访问令牌；过期时删除该组令牌并返回 401。

        只在刷新令牌属于请求租户时处理（Java 跨租户时在构建用户信息处 NPE 返回系统异常；家族统一返回「无效的刷新
        令牌」）。签发在事务里锁住用户行与刷新令牌行：刷新令牌已被吊销、用户已停用或删除时同样返回「无效的刷新令牌」。
        """
        async with self._db.session() as session:
            found = await repository.select_refresh_token(session, GLOBAL_LOOKUP, refresh_token)
        if found is None:
            raise invalid_refresh_token()
        if scope.tenant_id != found["tenant_id"]:
            logger.warning(
                "刷新令牌不属于请求租户", extra={"tokenTenant": found["tenant_id"], "requestTenant": str(scope)}
            )
            raise invalid_refresh_token()
        owned = TenantScope.of(found["tenant_id"])
        client = await self._clients.valid_oauth_client(client_id)
        if client_id != found["client_id"]:
            raise refresh_client_mismatch()
        removed: list[str] = []
        created: AccessToken | None = None
        async with self._db.session() as session, session.begin():
            # 锁顺序与吊销一致：先用户行，再刷新令牌；过期与用户状态都按锁住后的当前行判断
            active = await self._lock_active_user(session, owned, found["user_id"], found["user_type"])
            locked = await repository.select_refresh_token(session, owned, refresh_token, lock=True)
            if locked is None:
                raise invalid_refresh_token()
            if self._expired(locked["expires_time"]):
                # Java 先判过期：删除该组令牌并提交，再返回 401（与用户是否停用无关）
                # 两处 deleteById 都填充审计列：updater 为请求的登录用户，匿名时为 NULL
                now = self._db.now()
                removed = await self._remove_access_tokens_by_refresh_token(
                    session, owned, refresh_token, None, now, operator
                )
                if await repository.delete_refresh_tokens_by_ids(session, owned, [locked["id"]], now, operator):
                    removed.append(refresh_token)
            elif not active:
                raise invalid_refresh_token()
            else:
                created = await self._insert_access_token(session, locked, locked["scopes"], client, operator)
        if created is None:
            await self._after_commit(self._uncache(removed))
            raise refresh_expired()
        await self._after_commit(self._cache_access_token(created))
        return created

    async def check_access_token(self, token: str) -> LoginUser:
        """Java checkAccessToken：全局识别；访问令牌查不到时再按刷新令牌查（Java getAccessToken，WebSocket 等只能带
        一个令牌的场景）。令牌不存在或过期时抛出 401 业务异常。"""
        async with self._db.session() as session:
            row = await repository.select_access_token(session, GLOBAL_LOOKUP, token)
            found = AccessToken.of_row(row) if row is not None else None
            if found is None:
                refresh = await repository.select_refresh_token(session, GLOBAL_LOOKUP, token)
                if refresh is not None and not self._expired(refresh["expires_time"]):
                    info = await self._build_user_info(
                        session, refresh["tenant_id"], refresh["user_id"], refresh["user_type"]
                    )
                    found = AccessToken(
                        id=refresh["id"],
                        access_token=refresh["refresh_token"],
                        refresh_token=refresh["refresh_token"],
                        user_id=refresh["user_id"],
                        user_type=refresh["user_type"],
                        user_info=info,
                        client_id=refresh["client_id"],
                        scopes=refresh["scopes"],
                        expires_time=refresh["expires_time"],
                        tenant_id=refresh["tenant_id"],
                    )
        if found is None:
            raise access_not_found()
        if self._expired(found.expires_time):
            raise access_expired()
        return _login_user_of(found)

    async def _remove_access_tokens_by_refresh_token(
        self,
        session: AsyncSession,
        scope: TenantScope,
        refresh_token: str,
        current: AccessToken | None,
        now: datetime,
        operator: int | None,
    ) -> list[str]:
        """删除同一刷新令牌下的访问令牌（租户内），返回实际被本次删除的访问令牌值。
        锁序：先锁刷新令牌行，等并发的刷新签发提交并挡住之后的签发；再加锁读取该组访问令牌。"""
        await repository.select_refresh_token(session, scope, refresh_token, lock=True)
        rows = await repository.select_access_tokens_by_refresh_token_for_update(session, scope, refresh_token)
        tokens: list[tuple[int, str]] = [(row["id"], row["access_token"]) for row in rows]
        if current is not None and all(token_id != current.id for token_id, _ in tokens):
            tokens.append((current.id, current.access_token))
        removed: list[str] = []
        for token_id, value in tokens:
            if await repository.delete_access_token_by_id(session, scope, token_id, now, operator):
                removed.append(value)
        return removed

    async def remove_access_token(
        self, scope: TenantScope, access_token: str, operator: int | None
    ) -> AccessToken | None:
        """Java removeAccessToken：删除同一刷新令牌下的全部访问令牌和刷新令牌。只处理属于请求租户的令牌；令牌不存在、
        不属于请求租户或已被并发删除时返回 None，调用方不记登出日志、不清缓存。

        访问令牌是 deleteById，填充 update_time 与 updater（operator 为请求的登录用户，匿名为 NULL）；刷新令牌是
        deleteByRefreshToken（delete(Wrapper)），不填充。"""
        async with self._db.session() as session:
            row = await repository.select_access_token(session, GLOBAL_LOOKUP, access_token)
        if row is None:
            return None
        found = AccessToken.of_row(row)
        if scope.tenant_id != found.tenant_id:
            logger.warning(
                "退出的令牌不属于请求租户，忽略", extra={"tokenTenant": found.tenant_id, "requestTenant": str(scope)}
            )
            return None
        owned = TenantScope.of(found.tenant_id)
        async with self._db.session() as session:
            transaction = await session.begin()
            try:
                tokens = await self._remove_access_tokens_by_refresh_token(
                    session, owned, found.refresh_token, found, self._db.now(), operator
                )
                refresh_deleted = await repository.delete_refresh_token(session, owned, found.refresh_token)
                if not tokens and not refresh_deleted:
                    await transaction.rollback()
                    return None
                await transaction.commit()
            except BaseException:
                await transaction.rollback()
                raise
        await self._after_commit(self._uncache([*tokens, found.refresh_token]))
        return found

    async def remove_admin_user_tokens(
        self, session: AsyncSession, scope: TenantScope, user_ids: Sequence[int], operator: int | None
    ) -> list[str]:
        """OAuth2TokenServiceImpl#removeAdminUserTokens：在调用方事务里按租户删除这些管理员的授权码、访问令牌（按主键
        升序逐个删）与刷新令牌，返回提交后要清理缓存的令牌值（访问令牌、它的刷新令牌、刷新令牌，去重保序）。

        调用方在 READ_COMMITTED 事务里先锁了用户行。锁序统一为用户行 → 刷新令牌行 → 访问令牌行（Java 先删访问令牌
        再删刷新令牌；这里与登出锁序一致先按主键锁刷新令牌，删除结果不变）。"""
        ids = list(dict.fromkeys(user_ids))
        tokens: dict[str, None] = {}
        now = self._db.now()  # 授权码、访问令牌、刷新令牌的 deleteById、deleteByIds 都填充审计列
        for start in range(0, len(ids), REMOVE_ADMIN_USER_TOKENS_BATCH_SIZE):
            batch = ids[start : start + REMOVE_ADMIN_USER_TOKENS_BATCH_SIZE]
            await repository.delete_codes_by_users(session, scope, batch, USER_TYPE_ADMIN, now, operator)
            refresh_rows = await repository.select_refresh_tokens_by_users(session, scope, batch, USER_TYPE_ADMIN)
            if refresh_rows:
                refresh_rows = await repository.lock_refresh_tokens_by_ids(
                    session, scope, [row["id"] for row in refresh_rows]
                )
            access_rows = await repository.select_access_tokens_by_users(session, scope, batch, USER_TYPE_ADMIN)
            for row in access_rows:
                await repository.delete_access_token_by_id(session, scope, row["id"], now, operator)
            if refresh_rows:
                await repository.delete_refresh_tokens_by_ids(
                    session, scope, [row["id"] for row in refresh_rows], now, operator
                )
            for row in access_rows:
                tokens.setdefault(row["access_token"], None)
            for row in access_rows:
                tokens.setdefault(row["refresh_token"], None)
            for row in refresh_rows:
                tokens.setdefault(row["refresh_token"], None)
        return list(tokens)

    async def get_access_token_page(
        self, scope: TenantScope, page: PageParam, filters: AccessTokenPageFilter
    ) -> PageResult[RowMapping]:
        """OAuth2TokenServiceImpl#getAccessTokenPage：请求租户内未过期的访问令牌。"""
        async with self._db.session() as session:
            return await repository.select_access_token_page(session, scope, page, filters, self._db.now())

    async def uncache_after_commit(self, tokens: Sequence[str]) -> None:
        """提交后清理令牌缓存：失败重试一次，仍失败只记日志（账号变更已提交）。"""
        if tokens:
            await self._after_commit(self._uncache_with_retry(list(tokens)))

    async def _uncache_with_retry(self, tokens: list[str]) -> None:
        keys = [REDIS_KEY_PREFIX + token for token in tokens]
        try:
            await self._redis.delete(*keys)
            return
        except Exception:
            logger.warning("清理账号的令牌缓存失败，重试一次", extra={"count": len(keys)}, exc_info=True)
        try:
            await self._redis.delete(*keys)
        except Exception:
            logger.error("账号变更已提交，清理令牌缓存失败", extra={"count": len(keys)}, exc_info=True)

    async def _after_commit(self, task: Coroutine[Any, Any, None]) -> None:
        """提交后的副作用不随请求取消；任务有强引用，停机时由 post_commit.drain 等待。"""
        await self.post_commit.run(task)

    async def _cache_access_token(self, token: AccessToken) -> None:
        """提交后写 Redis 缓存（Java JsonUtils.toJsonString(OAuth2AccessTokenDO)，审计字段置空）。失败只记日志；写入后
        按令牌所属租户复核令牌行仍在，已被并发撤销或复核失败时删掉刚写的缓存（鉴权仍以数据库为准）。"""
        ttl = int((token.expires_time - self._db.now()).total_seconds())
        if ttl <= 0:
            return
        value = dumps(
            {
                "id": token.id,
                "accessToken": token.access_token,
                "refreshToken": token.refresh_token,
                "userId": token.user_id,
                "userType": token.user_type,
                "userInfo": _json_or_none(token.user_info),
                "clientId": token.client_id,
                "scopes": _json_or_none(token.scopes),
                "expiresTime": token.expires_time,
                "tenantId": token.tenant_id,
                "createTime": None,
                "updateTime": None,
                "creator": None,
                "updater": None,
                "deleted": None,
            }
        ).decode("utf-8")
        try:
            await self._redis.set(REDIS_KEY_PREFIX + token.access_token, value, ex=ttl)
        except Exception:
            logger.warning("写入访问令牌缓存失败，令牌已生效", extra={"userId": token.user_id}, exc_info=True)
            return
        try:
            async with self._db.session() as session:
                alive = await repository.exists_access_token(session, TenantScope.of(token.tenant_id), token.id)
        except Exception:
            logger.warning("复核访问令牌失败，删除刚写入的缓存", extra={"userId": token.user_id}, exc_info=True)
            alive = False
        if not alive:
            await self._uncache([token.access_token])

    async def _uncache(self, tokens: list[str]) -> None:
        if not tokens:
            return
        try:
            await self._redis.delete(*[REDIS_KEY_PREFIX + token for token in tokens])
        except Exception:
            logger.error("清理访问令牌缓存失败", extra={"count": len(tokens)}, exc_info=True)


def _json_or_none(text: str | None) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _login_user_of(token: AccessToken) -> LoginUser:
    info: dict[str, str] = {}
    parsed = _json_or_none(token.user_info)
    if isinstance(parsed, dict):
        info = {str(key): str(value) for key, value in parsed.items() if value is not None}
    scopes: tuple[str, ...] = ()
    parsed_scopes = _json_or_none(token.scopes)
    if isinstance(parsed_scopes, list):
        scopes = tuple(str(item) for item in parsed_scopes)
    return LoginUser(
        id=token.user_id,
        user_type=token.user_type,
        tenant_id=token.tenant_id,
        expires_time=token.expires_time,
        scopes=scopes,
        info=info,
    )
