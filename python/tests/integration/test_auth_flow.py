"""登录纵切的真库集成：真实 MySQL 或 PostgreSQL 与 Redis，经 ASGI 进程内调用路由。

覆盖：滑块验证码 → 登录 → 权限信息 → 刷新 → 登出；两租户互不可见；刷新令牌过期与用户停用；票据并发只用一次；
提交后 Redis 写入失败不影响结果；签发事务被取消、客户端重复、签发前用户被停用时整体回滚（不留成功日志）；
验证码挑战与票据真实过期。
"""

from __future__ import annotations

import asyncio
import json
import secrets
from typing import Any

import pytest

from app.framework.captcha import engine as captcha_engine
from app.framework.captcha.codec import encrypt
from app.framework.db import POSTGRESQL
from app.system.oauth2 import token_repository
from app.system.user import repository as user_repository

from .conftest import Env

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

LOGIN = "/admin-api/system/auth/login"
INFO = "/admin-api/system/auth/get-permission-info"
REFRESH = "/admin-api/system/auth/refresh-token"
LOGOUT = "/admin-api/system/auth/logout"
UNAUTHORIZED = {"code": 401, "data": None, "msg": "账号未登录"}


async def solve(env: Env) -> str:
    """按前端方式完成滑块：正确坐标从本轮专用 Redis 读取。"""
    body = (await env.client.post("/admin-api/system/captcha/get", json={"captchaType": "blockPuzzle"})).json()
    assert body["repCode"] == "0000", body
    token, key = body["repData"]["token"], body["repData"]["secretKey"]
    point = json.loads(await env.resources.redis.get("RUNNING:CAPTCHA:" + token))
    plain = json.dumps({"x": point["x"] + 0.75, "y": 5}, separators=(",", ":"))
    checked = (
        await env.client.post(
            "/admin-api/system/captcha/check",
            json={"captchaType": "blockPuzzle", "token": token, "pointJson": encrypt(plain, key)},
        )
    ).json()
    assert checked["repCode"] == "0000", checked
    return encrypt(token + "---" + plain, key)


async def login(env: Env, tenant_id: int, username: str, password: str) -> dict[str, Any]:
    body: dict[str, Any] = {"username": username, "password": password}
    if env.captcha_enable:
        body["captchaVerification"] = await solve(env)
    response = await env.client.post(LOGIN, json=body, headers={"tenant-id": str(tenant_id)})
    assert response.status_code == 200
    result: dict[str, Any] = response.json()
    return result


def bearer(token: str, tenant_id: int) -> dict[str, str]:
    return {"Authorization": "Bearer " + token, "tenant-id": str(tenant_id)}


async def test_login_permission_refresh_logout(env: Env) -> None:
    tenant_id = await env.create_tenant()
    user_id, username, password = await env.create_admin(tenant_id)
    body = await login(env, tenant_id, username, password)
    assert body["code"] == 0 and body["msg"] == "", body
    assert list(body["data"]) == ["userId", "accessToken", "refreshToken", "expiresTime"]
    access, refresh = body["data"]["accessToken"], body["data"]["refreshToken"]
    assert body["data"]["userId"] == user_id
    cached = json.loads(await env.resources.redis.get("oauth2_access_token:" + access))
    assert (cached["userId"], cached["userType"], cached["tenantId"], cached["userInfo"]) == (
        user_id,
        2,
        tenant_id,
        {"nickname": username, "deptId": None},
    )
    assert await env.sql("SELECT login_ip FROM system_users WHERE id = :id", id=user_id) == [("10.1.2.3",)]
    rows = await env.sql(
        "SELECT log_type, result, user_id, user_ip, trace_id, creator FROM system_login_log "
        "WHERE tenant_id = :t ORDER BY id",
        t=tenant_id,
    )
    # 匿名登录：DefaultDBFieldHandler 没有当前用户，creator 写 NULL（公共 E2E test_login_audit_fields_and_ip_width）
    assert rows == [(100, 0, user_id, "10.1.2.3", "", None)]

    info = (await env.client.get(INFO, headers=bearer(access, tenant_id))).json()
    assert info["code"] == 0
    assert info["data"]["user"] == {
        "id": user_id,
        "nickname": username,
        "avatar": "",
        "deptId": None,
        "username": username,
        "email": "",
    }
    assert info["data"]["roles"] == ["super_admin"]
    assert "system:user:query" in info["data"]["permissions"] and info["data"]["menus"]

    refreshed = await env.client.post(f"{REFRESH}?refreshToken={refresh}", headers={"tenant-id": str(tenant_id)})
    data = refreshed.json()["data"]
    assert data["refreshToken"] == refresh and data["accessToken"] != access
    # 刷新不吊销旧的访问令牌；带令牌刷新时新令牌的审计字段记该用户
    refreshed_with_token = await env.client.post(
        REFRESH, data={"refreshToken": refresh}, headers=bearer(access, tenant_id)
    )
    newest = refreshed_with_token.json()["data"]["accessToken"]
    assert await env.sql("SELECT creator FROM system_oauth2_access_token WHERE access_token = :a", a=newest) == [
        (str(user_id),)
    ]

    out = (await env.client.post(LOGOUT, headers=bearer(access, tenant_id))).json()
    assert out == {"code": 0, "data": True, "msg": ""}
    for token in (access, data["accessToken"], newest, refresh):
        assert (await env.client.get(INFO, headers=bearer(token, tenant_id))).json() == UNAUTHORIZED
        assert await env.resources.redis.get("oauth2_access_token:" + token) is None
    assert (
        await env.client.post(f"{REFRESH}?refreshToken={refresh}", headers={"tenant-id": str(tenant_id)})
    ).json() == {"code": 400, "data": None, "msg": "无效的刷新令牌"}
    logs = await env.sql("SELECT log_type, result FROM system_login_log WHERE tenant_id = :t ORDER BY id", t=tenant_id)
    assert logs == [(100, 0), (200, 0)]
    # 再次退出与无效令牌退出都返回 true，不再记日志
    assert (await env.client.post(LOGOUT, headers=bearer("nope", tenant_id))).json()["data"] is True
    assert len(await env.sql("SELECT id FROM system_login_log WHERE tenant_id = :t", t=tenant_id)) == 2


async def test_two_tenants_are_isolated(env: Env) -> None:
    tenant_a, tenant_b = await env.create_tenant(), await env.create_tenant()
    _, username, password = await env.create_admin(tenant_a)
    # 用户名只在本租户内查找
    assert (await login(env, tenant_b, username, password))["code"] == 1_002_000_000
    body = await login(env, tenant_a, username, password)
    access, refresh = body["data"]["accessToken"], body["data"]["refreshToken"]
    assert (await env.client.get(INFO, headers=bearer(access, tenant_b))).json() == {
        "code": 403,
        "data": None,
        "msg": "您无权访问该租户的数据",
    }
    assert (
        await env.client.post(f"{REFRESH}?refreshToken={refresh}", headers={"tenant-id": str(tenant_b)})
    ).json() == {"code": 400, "data": None, "msg": "无效的刷新令牌"}
    # B 租户下看不到 A 的角色授权：B 的用户权限信息为空
    _, other, other_password = await env.create_admin(tenant_b)
    await env.sql("DELETE FROM system_user_role WHERE tenant_id = :t", t=tenant_b)
    other_access = (await login(env, tenant_b, other, other_password))["data"]["accessToken"]
    info = (await env.client.get(INFO, headers=bearer(other_access, tenant_b))).json()["data"]
    assert (info["roles"], info["permissions"], info["menus"]) == ([], [], [])


async def test_refresh_expired_and_disabled_user(env: Env) -> None:
    tenant_id = await env.create_tenant()
    user_id, username, password = await env.create_admin(tenant_id)
    body = await login(env, tenant_id, username, password)
    access, refresh = body["data"]["accessToken"], body["data"]["refreshToken"]
    await env.sql("UPDATE system_users SET status = 1 WHERE id = :id", id=user_id)
    assert (
        await env.client.post(f"{REFRESH}?refreshToken={refresh}", headers={"tenant-id": str(tenant_id)})
    ).json() == {"code": 400, "data": None, "msg": "无效的刷新令牌"}
    await env.sql(
        "UPDATE system_oauth2_refresh_token SET expires_time = '2020-01-01 00:00:00' WHERE refresh_token = :r",
        r=refresh,
    )
    assert (
        await env.client.post(f"{REFRESH}?refreshToken={refresh}", headers={"tenant-id": str(tenant_id)})
    ).json() == {"code": 401, "data": None, "msg": "刷新令牌已过期"}
    rows = await env.sql("SELECT deleted + 0 FROM system_oauth2_access_token WHERE refresh_token = :r", r=refresh)
    assert rows == [(1,)]
    assert await env.resources.redis.get("oauth2_access_token:" + access) is None


async def test_bad_password_disabled_user_and_tenant_errors(env: Env) -> None:
    tenant_id = await env.create_tenant()
    _, username, password = await env.create_admin(tenant_id)
    assert (await login(env, tenant_id, username, "wrong123")) == {
        "code": 1_002_000_000,
        "data": None,
        "msg": "登录失败，账号密码不正确",
    }
    suffix = secrets.token_hex(3)
    await env.create_user(tenant_id, "itoff" + suffix, "pass1234", status=1)
    assert (await login(env, tenant_id, "itoff" + suffix, "pass1234"))["code"] == 1_002_000_001
    logs = await env.sql("SELECT username, result FROM system_login_log WHERE tenant_id = :t ORDER BY id", t=tenant_id)
    assert logs == [(username, 10), ("itoff" + suffix, 20)]
    disabled = await env.create_tenant(name="it 禁用 " + suffix, status=1)
    assert (await login(env, disabled, username, password)) == {
        "code": 1_002_015_001,
        "data": None,
        "msg": f"名字为【it 禁用 {suffix}】的租户已被禁用",
    }


async def test_ticket_is_used_once_under_concurrency(env: Env) -> None:
    if not env.captcha_enable:
        pytest.skip("关闭验证码时登录不校验票据")
    tenant_id = await env.create_tenant()
    _, username, password = await env.create_admin(tenant_id)
    ticket = await solve(env)
    body = {"username": username, "password": password, "captchaVerification": ticket}
    responses = await asyncio.gather(
        *(env.client.post(LOGIN, json=body, headers={"tenant-id": str(tenant_id)}) for _ in range(6))
    )
    codes = sorted(response.json()["code"] for response in responses)
    assert codes == [0] + [1_002_000_004] * 5


async def test_redis_failure_after_commit_keeps_login(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id = await env.create_tenant()
    _, username, password = await env.create_admin(tenant_id)
    ticket = await solve(env) if env.captcha_enable else None

    async def broken_set(*args: Any, **kwargs: Any) -> None:
        raise ConnectionError("模拟 Redis 写入失败")

    monkeypatch.setattr(env.resources.redis, "set", broken_set)
    body: dict[str, Any] = {"username": username, "password": password}
    if ticket:
        body["captchaVerification"] = ticket
    result = (await env.client.post(LOGIN, json=body, headers={"tenant-id": str(tenant_id)})).json()
    assert result["code"] == 0
    access = result["data"]["accessToken"]
    assert (await env.client.get(INFO, headers=bearer(access, tenant_id))).json()["code"] == 0


async def test_cancelled_issue_rolls_back(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """签发事务在插入访问令牌时被取消（模拟客户端断开）：刷新令牌一起回滚，库里没有残留。"""
    tenant_id = await env.create_tenant()
    user_id, username, password = await env.create_admin(tenant_id)
    ticket = await solve(env) if env.captcha_enable else None

    async def cancelled(*args: Any, **kwargs: Any) -> int:
        raise asyncio.CancelledError

    monkeypatch.setattr(token_repository, "insert_access_token", cancelled)
    body: dict[str, Any] = {"username": username, "password": password}
    if ticket:
        body["captchaVerification"] = ticket
    with pytest.raises(asyncio.CancelledError):
        await env.client.post(LOGIN, json=body, headers={"tenant-id": str(tenant_id)})
    assert await env.sql("SELECT COUNT(*) FROM system_oauth2_refresh_token WHERE user_id = :u", u=user_id) == [(0,)]
    # 成功日志、最后登录信息与签发同一事务：一起回滚
    assert await env.sql("SELECT COUNT(*) FROM system_login_log WHERE tenant_id = :t", t=tenant_id) == [(0,)]
    assert await env.sql("SELECT login_ip, login_date FROM system_users WHERE id = :id", id=user_id) == [("", None)]


async def test_duplicate_oauth_client_is_system_error_without_success_log(env: Env) -> None:
    """Java selectByClientId 走 selectOne：同一 client_id 有两行未删除记录时 TooManyResultsException → 系统异常；
    签发失败时不留成功日志、不改最后登录时间。"""
    tenant_id = await env.create_tenant()
    user_id, username, password = await env.create_admin(tenant_id)
    schema = "current_schema()" if env.db.kind == POSTGRESQL else "DATABASE()"
    columns = [
        row[0]
        for row in await env.sql(
            f"SELECT column_name FROM information_schema.columns WHERE table_schema = {schema} "
            "AND table_name = 'system_oauth2_client' AND column_name <> 'id' ORDER BY ordinal_position"
        )
    ]
    listed = ", ".join(columns)
    source = "FROM system_oauth2_client WHERE client_id = 'default' AND deleted = 0 ORDER BY id LIMIT 1"
    if env.db.kind == POSTGRESQL:
        # 表的主键没有默认值：编号取 system_oauth2_client_seq（同 insert_returning_id）
        [(duplicate,)] = await env.sql(
            f"INSERT INTO system_oauth2_client (id, {listed}) "
            f"SELECT nextval('system_oauth2_client_seq'), {listed} {source} RETURNING id"
        )
    else:
        duplicate = await env.insert(f"INSERT INTO system_oauth2_client ({listed}) SELECT {listed} {source}")
    try:
        assert await login(env, tenant_id, username, password) == {"code": 500, "data": None, "msg": "系统异常"}
    finally:
        await env.sql("DELETE FROM system_oauth2_client WHERE id = :id", id=duplicate)
    assert await env.sql("SELECT COUNT(*) FROM system_login_log WHERE tenant_id = :t", t=tenant_id) == [(0,)]
    assert await env.sql("SELECT login_ip, login_date FROM system_users WHERE id = :id", id=user_id) == [("", None)]
    assert await env.sql("SELECT COUNT(*) FROM system_oauth2_refresh_token WHERE user_id = :u", u=user_id) == [(0,)]


async def test_user_disabled_during_issue(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """密码校验通过后、签发事务锁住用户行之前用户被停用：锁内复核返回「账号被禁用」，只记失败日志。"""
    tenant_id = await env.create_tenant()
    user_id, username, password = await env.create_admin(tenant_id)
    original = user_repository.update_login

    async def disable_first(*args: Any, **kwargs: Any) -> None:
        # 另一连接先停用并提交，随后签发事务才锁住用户行
        await env.sql("UPDATE system_users SET status = 1 WHERE id = :id", id=user_id)
        await original(*args, **kwargs)

    monkeypatch.setattr(user_repository, "update_login", disable_first)
    assert await login(env, tenant_id, username, password) == {
        "code": 1_002_000_001,
        "data": None,
        "msg": "登录失败，账号被禁用",
    }
    logs = await env.sql("SELECT user_id, result FROM system_login_log WHERE tenant_id = :t ORDER BY id", t=tenant_id)
    assert logs == [(user_id, 20)]
    assert await env.sql("SELECT login_date FROM system_users WHERE id = :id", id=user_id) == [(None,)]
    assert await env.sql("SELECT COUNT(*) FROM system_oauth2_refresh_token WHERE user_id = :u", u=user_id) == [(0,)]


async def test_captcha_challenge_and_ticket_really_expire(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """缩短 Redis 过期时间后真实等待过期：一级挑战过期 → 6110；二次校验票据过期 → 登录报验证码已失效。"""
    if not env.captcha_enable:
        pytest.skip("关闭验证码时登录不校验票据")
    monkeypatch.setattr(captcha_engine, "EXPIRES_SECONDS", 1)
    body = (await env.client.post("/admin-api/system/captcha/get", json={"captchaType": "blockPuzzle"})).json()
    token, key = body["repData"]["token"], body["repData"]["secretKey"]
    assert 0 < await env.resources.redis.ttl("RUNNING:CAPTCHA:" + token) <= 1
    point = json.loads(await env.resources.redis.get("RUNNING:CAPTCHA:" + token))
    await asyncio.sleep(1.5)
    plain = json.dumps({"x": point["x"], "y": 5}, separators=(",", ":"))
    checked = (
        await env.client.post(
            "/admin-api/system/captcha/check",
            json={"captchaType": "blockPuzzle", "token": token, "pointJson": encrypt(plain, key)},
        )
    ).json()
    assert (checked["repCode"], checked["repMsg"]) == ("6110", "验证码已失效，请重新获取")

    monkeypatch.setattr(captcha_engine, "EXPIRES_SECONDS", 120)
    monkeypatch.setattr(captcha_engine, "SECOND_EXPIRES_SECONDS", 1)
    tenant_id = await env.create_tenant()
    _, username, password = await env.create_admin(tenant_id)
    ticket = await solve(env)
    await asyncio.sleep(1.5)
    response = await env.client.post(
        LOGIN,
        json={"username": username, "password": password, "captchaVerification": ticket},
        headers={"tenant-id": str(tenant_id)},
    )
    assert response.json() == {
        "code": 1_002_000_004,
        "data": None,
        "msg": "验证码不正确，原因：验证码已失效，请重新获取",
    }
