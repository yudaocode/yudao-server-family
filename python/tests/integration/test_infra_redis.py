"""Infra Redis 监控的真库集成：本轮专用 Redis，经 ASGI 进程内调用路由。

覆盖：INFO 原文按 Properties#load 解析后的键与遍历顺序（与 framework.common.util.properties 对同一份原文的结果
一致）、DBSIZE、INFO commandstats 换算出的命令统计（本次请求执行过的 info、dbsize 已计入）；权限码与未登录。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from redis.asyncio import Redis

from app.framework.common.util import properties

from .conftest import Env
from .test_auth_flow import UNAUTHORIZED
from .test_system_admin import FORBIDDEN, granted_user, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

PATH = "/infra/redis/get-monitor-info"


async def raw_info(env: Env) -> str:
    client = Redis(connection_pool=env.resources.redis.connection_pool)
    client.set_response_callback("INFO", lambda response, **_: response)
    execute: Callable[..., Awaitable[Any]] = client.execute_command
    text = await execute("INFO")
    assert isinstance(text, str)
    return text


async def test_monitor_info(env: Env) -> None:
    admin = await super_admin(env)
    body = await admin.call("GET", PATH)
    assert body["code"] == 0, body
    data = body["data"]
    assert list(data) == ["info", "dbSize", "commandStats"]
    info = data["info"]
    assert all(isinstance(key, str) and isinstance(value, str) for key, value in info.items())
    assert "redis_version" in info and "used_memory" in info
    # 键的集合与 INFO 原文的行序在相邻两次调用间不变，Properties 的遍历顺序只由二者决定
    assert list(info) == [key for key, _ in properties.load(await raw_info(env))]
    assert isinstance(data["dbSize"], int) and data["dbSize"] >= 1
    stats = {item["command"]: item for item in data["commandStats"]}
    assert all(list(item) == ["command", "calls", "usec"] for item in data["commandStats"])
    assert all(isinstance(item["usec"], int) for item in data["commandStats"])
    # 每次请求执行 INFO、DBSIZE、INFO commandstats 各一次，最后一次要到下次请求才计入
    again = {item["command"]: item for item in (await admin.call("GET", PATH))["data"]["commandStats"]}
    assert again["info"]["calls"] >= stats["info"]["calls"] + 2
    assert again["dbsize"]["calls"] >= stats["dbsize"]["calls"] + 1


async def test_monitor_permission(env: Env) -> None:
    admin = await super_admin(env)
    plain = await granted_user(env, admin.tenant_id, ())
    assert await plain.call("GET", PATH) == FORBIDDEN
    allowed = await granted_user(env, admin.tenant_id, ("infra:redis:get-monitor-info",))
    assert (await allowed.call("GET", PATH))["code"] == 0
    response = await env.client.get("/admin-api" + PATH)
    assert response.json() == UNAUTHORIZED
