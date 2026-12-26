"""登录日志管理端（/system/login-log/get、/page）的真库集成：真实登录产生的日志、status 筛选（true 只要成功，
false 只要失败）、账号与 IP 模糊、id 倒序、字段顺序、两租户隔离与权限码。断言来源：Java LoginLogController、
LoginLogMapper#selectPage、LoginLogRespVO。"""

from __future__ import annotations

from typing import Any

import pytest

from .conftest import Env
from .test_auth_flow import login
from .test_system_admin import FORBIDDEN, error, granted_user, ok, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


def ids(page: dict[str, Any]) -> list[int]:
    assert page["code"] == 0, page
    return [item["id"] for item in page["data"]["list"]]


async def test_login_log_page_and_get(env: Env) -> None:
    admin = await super_admin(env)
    (username,) = (await env.sql("SELECT username FROM system_users WHERE id = :id", id=admin.user_id))[0]
    assert (await login(env, admin.tenant_id, username, "wrong-password"))["code"] == 1_002_000_000
    rows = await env.sql(
        "SELECT id, result FROM system_login_log WHERE tenant_id = :t AND username = :u ORDER BY id",
        t=admin.tenant_id,
        u=username,
    )
    assert [int(row[1]) for row in rows] == [0, 10]
    success_id, failure_id = int(rows[0][0]), int(rows[1][0])

    assert ids(await admin.call("GET", "/system/login-log/page", username=username)) == [failure_id, success_id]
    assert ids(await admin.call("GET", "/system/login-log/page", username=username, status="true")) == [success_id]
    assert ids(await admin.call("GET", "/system/login-log/page", username=username, status="false")) == [failure_id]
    assert ids(await admin.call("GET", "/system/login-log/page", username=username[2:], userIp="10.1.2")) == [
        failure_id,
        success_id,
    ]
    assert ids(await admin.call("GET", "/system/login-log/page", username=username, userIp="192.0.2")) == []
    page = (await admin.call("GET", "/system/login-log/page", username=username, pageSize=1))["data"]
    assert (page["total"], [item["id"] for item in page["list"]]) == (2, [failure_id])
    assert (await admin.call("GET", "/system/login-log/page", status="maybe"))["code"] == 400

    got = await admin.call("GET", "/system/login-log/get", id=success_id)
    assert list(got["data"]) == [
        "id",
        "logType",
        "userId",
        "userType",
        "traceId",
        "username",
        "result",
        "userIp",
        "userAgent",
        "createTime",
    ]
    data = got["data"]
    assert (data["logType"], data["userId"], data["userType"], data["traceId"], data["result"], data["userIp"]) == (
        100,
        admin.user_id,
        2,
        env.empty,
        0,
        "10.1.2.3",
    )
    assert isinstance(data["createTime"], int)
    assert await admin.call("GET", "/system/login-log/get", id=999_999_999) == ok(None)
    assert await admin.call("GET", "/system/login-log/get") == error(400, "请求参数缺失:id")

    # 另一租户看不到这些日志
    other = await super_admin(env)
    assert await other.call("GET", "/system/login-log/get", id=success_id) == ok(None)
    assert ids(await other.call("GET", "/system/login-log/page", username=username)) == []

    # 没有 system:login-log:query 时 403
    plain = await granted_user(env, admin.tenant_id, ("system:dept:query",))
    assert await plain.call("GET", "/system/login-log/page") == FORBIDDEN
    assert await plain.call("GET", "/system/login-log/get", id=success_id) == FORBIDDEN
