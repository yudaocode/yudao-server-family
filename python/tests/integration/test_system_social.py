"""社交登录的真库集成：本轮专用 MySQL 或 PostgreSQL 与 Redis，平台请求由 httpx.MockTransport 应答（钉钉接口形状）。

覆盖：
- RedisStateStore：24 小时 TTL、上下文不符不通过也不消耗、一次性、并发消费只通过一次；
- 授权地址写 state → 社交登录未绑定时留 10 分钟接续记录 → 账号密码登录绑定取用接续记录（不再请求平台）→ 再次社交登录
  得到用户；凭据原地变更后接续记录作废；被禁用的用户不能绑定；解绑与绑定列表；保存的社交用户不含授权材料；
- 社交客户端查重遇到多行（selectOne）按系统异常，不写入新行；同一 openid 的社交用户有多行时用编号最小的一行
  （selectFirstOne），登录、绑定、解绑都成功。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.framework.common.exception import ServiceException
from app.framework.tenant import TenantScope
from app.system.social.provider import STATE_KEY_PREFIX, RedisStateStore, SocialPlatform
from app.system.social.schemas import SocialClientSaveReqVO
from app.system.social.service import CONTINUATION_KEY_PREFIX, BindPurpose, SocialService, continuation_key

from .conftest import Env
from .test_system_admin import SYSTEM_ERROR, suffix, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

ADMIN = 2
DINGTALK = 20


async def test_redis_state_store_compare_and_delete(env: Env) -> None:
    redis = env.resources.redis
    store = RedisStateStore(redis)
    state, binding = "python-it-state-" + suffix(), "1:2:20:7"
    key = STATE_KEY_PREFIX + state
    try:
        await store.save(state, binding)
        assert 23 * 3600 < await redis.ttl(key) <= 24 * 3600
        for other in ("9:2:20:7", "1:3:20:7", "1:2:30:7", "1:2:20:8", ""):
            assert not await store.consume(state, other)
        assert await redis.exists(key) == 1, "不一致的请求不应消耗 state"
        assert await store.consume(state, binding)
        assert not await store.consume(state, binding), "一个 state 只能用一次"
        assert await redis.exists(key) == 0
        assert not await store.consume("python-it-missing-" + suffix(), binding)

        await store.save(state, binding)
        results = await asyncio.gather(*(store.consume(state, binding) for _ in range(16)))
        assert results.count(True) == 1
    finally:
        await redis.delete(key)


class DingTalk:
    """钉钉接口形状的假平台：授权码 X 换到令牌 AT-X，用户标识为 u-X。"""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if request.url.path == "/v1.0/oauth2/userAccessToken":
            code = json.loads(request.content)["code"]
            body: dict[str, Any] = {"accessToken": "AT-" + code, "refreshToken": "RT", "expireIn": 7200}
        else:
            token = request.headers["x-acs-dingtalk-access-token"]
            body = {"unionId": "u-" + token[3:], "openId": "o", "nick": "钉" * 40, "avatarUrl": "http://a/1"}
        return httpx.Response(200, json=body)


async def _authorize(service: SocialService, scope: TenantScope) -> str:
    url = await service.get_authorize_url(scope, DINGTALK, ADMIN, "https://example.com/cb")
    return parse_qs(urlsplit(url).query)["state"][0]


async def _expect(awaitable: Any, msg: str) -> None:
    with pytest.raises(ServiceException) as caught:
        await awaitable
    assert caught.value.msg == msg


async def test_social_login_bind_flow(env: Env) -> None:
    fake = DingTalk()
    redis = env.resources.redis
    service = SocialService(
        env.db, redis, SocialPlatform(RedisStateStore(redis), "http://127.0.0.1:9", httpx.MockTransport(fake))
    )
    tenant = await env.create_tenant()
    scope = TenantScope.of(tenant)
    tag = suffix()
    user_id = await env.create_user(tenant, "itsoc" + tag, "Pw123456")

    # 未配置、停用的客户端
    await _expect(service.get_authorize_url(scope, DINGTALK, ADMIN, ""), "社交授权失败，原因是：社交平台未配置")
    await _expect(service.get_authorize_url(scope, 99, ADMIN, ""), "社交授权失败，原因是：社交平台未开启")
    req = SocialClientSaveReqVO(
        name="钉钉", social_type=DINGTALK, user_type=ADMIN, client_id="cid", client_secret="sec", status=1
    )
    client_id = await service.create_social_client(scope, None, req)
    await _expect(service.get_authorize_url(scope, DINGTALK, ADMIN, ""), "社交授权失败，原因是：社交平台未配置")
    await _expect(service.create_social_client(scope, None, req), "社交客户端已存在配置")
    await service.update_social_client(
        scope, None, SocialClientSaveReqVO(**{**req.model_dump(), "id": client_id, "status": 0})
    )

    # 社交登录：未绑定 → 接续记录
    state = await _authorize(service, scope)
    assert await service.get_social_user_by_code(scope, ADMIN, DINGTALK, "c1", state) is None
    # 键里只有授权码与 state 的摘要
    keys = [key async for key in redis.scan_iter(f"{CONTINUATION_KEY_PREFIX}{tenant}:{ADMIN}:{DINGTALK}:*")]
    assert keys == [continuation_key(tenant, ADMIN, DINGTALK, "c1", state)]
    assert state not in keys[0]
    assert 0 < await redis.ttl(keys[0]) <= 600
    # state 已被消费：同一 code、state 再次社交登录失败
    await _expect(
        service.get_social_user_by_code(scope, ADMIN, DINGTALK, "c1", state),
        "社交授权失败，原因是：Illegal state [DINGTALK_V2]",
    )
    rows = await env.sql(
        "SELECT openid, token, code, state, nickname, raw_token_info, raw_user_info FROM system_social_user "
        "WHERE tenant_id = :t AND deleted = 0",
        t=tenant,
    )
    assert len(rows) == 1
    openid, token, code, saved_state, nickname, raw_token, raw_user = rows[0]
    assert (openid, token, code, saved_state) == ("u-c1", None, env.empty, None)
    assert nickname == "钉" * 32
    assert "AT-c1" not in raw_token and "AT-c1" not in raw_user and '"accessToken":null' in raw_token

    # 账号密码登录并绑定：取用接续记录，不再请求平台
    calls = fake.calls
    bound = await service.bind_social_user(scope, user_id, ADMIN, DINGTALK, "c1", state, None, BindPurpose.LOGIN)
    assert bound == "u-c1" and fake.calls == calls
    assert await redis.exists(keys[0]) == 0, "接续记录只能用一次"
    assert [row.openid for row in await service.get_social_user_list(scope, user_id, ADMIN)] == ["u-c1"]

    # 再次社交登录得到绑定的用户
    state = await _authorize(service, scope)
    assert await service.get_social_user_by_code(scope, ADMIN, DINGTALK, "c1", state) == user_id

    # 凭据原地变更后，接续记录作废
    state = await _authorize(service, scope)
    assert await service.get_social_user_by_code(scope, ADMIN, DINGTALK, "c2", state) is None
    await service.update_social_client(
        scope, None, SocialClientSaveReqVO(**{**req.model_dump(), "id": client_id, "status": 0, "client_secret": "s2"})
    )
    await _expect(
        service.bind_social_user(scope, user_id, ADMIN, DINGTALK, "c2", state, None, BindPurpose.LOGIN),
        "社交授权失败，原因是：社交平台配置已变更，请重新授权",
    )

    # 个人中心绑定：换绑同一平台的另一个社交用户，旧绑定删除
    state = await _authorize(service, scope)
    assert (
        await service.bind_social_user(scope, user_id, ADMIN, DINGTALK, "c3", state, user_id, BindPurpose.PROFILE)
        == "u-c3"
    )
    assert [row.openid for row in await service.get_social_user_list(scope, user_id, ADMIN)] == ["u-c3"]

    # 被禁用的用户不能绑定
    disabled = await env.create_user(tenant, "itdis" + tag, "Pw123456", status=1)
    state = await _authorize(service, scope)
    await _expect(
        service.bind_social_user(scope, disabled, ADMIN, DINGTALK, "c4", state, None, BindPurpose.PROFILE),
        f"名字为【itdis{tag}】的用户已被禁用",
    )

    # 解绑
    await _expect(service.unbind_social_user(scope, user_id, ADMIN, DINGTALK, None), "社交授权失败，找不到对应的用户")
    await service.unbind_social_user(scope, user_id, ADMIN, DINGTALK, "u-c3")
    assert await service.get_social_user_list(scope, user_id, ADMIN) == []


async def test_social_user_duplicate_rows(env: Env) -> None:
    redis = env.resources.redis
    service = SocialService(
        env.db, redis, SocialPlatform(RedisStateStore(redis), "http://127.0.0.1:9", httpx.MockTransport(DingTalk()))
    )
    tenant = await env.create_tenant()
    scope = TenantScope.of(tenant)
    user_id = await env.create_user(tenant, "itdup" + suffix(), "Pw123456")
    req = SocialClientSaveReqVO(
        name="钉钉", social_type=DINGTALK, user_type=ADMIN, client_id="cid", client_secret="sec", status=0
    )
    await service.create_social_client(scope, None, req)
    sql = (
        "INSERT INTO system_social_user (type, openid, raw_token_info, nickname, raw_user_info, code, tenant_id) "
        "VALUES (20, 'u-dup', '{}', :n, '{}', 'x', :t)"
    )
    first = await env.insert(sql, n="甲", t=tenant)
    second = await env.insert(sql, n="乙", t=tenant)

    # 社交登录：没有绑定，更新第一行、不新增
    state = await _authorize(service, scope)
    assert await service.get_social_user_by_code(scope, ADMIN, DINGTALK, "dup", state) is None
    rows = await env.sql("SELECT id, nickname FROM system_social_user WHERE tenant_id = :t ORDER BY id", t=tenant)
    assert [(int(row[0]), row[1]) for row in rows] == [(first, "钉" * 32), (second, "乙")]

    # 绑定到第一行，之后社交登录得到该用户
    state = await _authorize(service, scope)
    await service.bind_social_user(scope, user_id, ADMIN, DINGTALK, "dup", state, user_id, BindPurpose.PROFILE)
    assert [int(row.id) for row in await service.get_social_user_list(scope, user_id, ADMIN)] == [first]
    state = await _authorize(service, scope)
    assert await service.get_social_user_by_code(scope, ADMIN, DINGTALK, "dup", state) == user_id

    await service.unbind_social_user(scope, user_id, ADMIN, DINGTALK, "u-dup")
    assert await service.get_social_user_list(scope, user_id, ADMIN) == []


async def test_social_client_duplicate_rows(env: Env) -> None:
    admin = await super_admin(env)
    sql = (
        "INSERT INTO system_social_client (name, social_type, user_type, client_id, client_secret, status, tenant_id) "
        "VALUES (:n, 20, 2, 'cid', 'sec', 0, :t)"
    )
    first = await env.insert(sql, n="a", t=admin.tenant_id)
    await env.insert(sql, n="b", t=admin.tenant_id)
    body = {"name": "c", "socialType": 20, "userType": 2, "clientId": "x", "clientSecret": "y", "status": 0}
    assert await admin.call("POST", "/system/social-client/create", body) == SYSTEM_ERROR
    assert await admin.call("PUT", "/system/social-client/update", {**body, "id": first}) == SYSTEM_ERROR
    result = await admin.call("GET", "/system/auth/social-auth-redirect", type=20, redirectUri="https://x/cb")
    assert result == SYSTEM_ERROR
    rows = await env.sql("SELECT name FROM system_social_client WHERE tenant_id = :t ORDER BY id", t=admin.tenant_id)
    assert [row.name for row in rows] == ["a", "b"]
