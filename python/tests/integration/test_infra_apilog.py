"""Infra API 访问日志与错误日志的真库集成：真实 MySQL 或 PostgreSQL 与 Redis，经 ASGI 进程内调用路由，写入经
ApiLogDispatcher 异步落库（用例里先 drain 再查表）。

覆盖：访问日志的列（处理器元数据、结果码、请求参数脱敏、租户、creator 不写）、系统异常写错误日志（异常列、操作人、
处理状态），超出列宽的 user_ip 按 MySQL strict（PostgreSQL 同）规则丢失或截掉空白，request_params 截到 8000；
管理端查询与处理状态（1_001_002_000、1_001_002_001、状态值不校验），两租户隔离，权限码与参数先于权限。
"""

from __future__ import annotations

import json
import secrets
from typing import Any

import pytest
from sqlalchemy import text

from app.framework.db import ORACLE

from .conftest import Env
from .test_auth_flow import INFO, bearer
from .test_system_admin import FORBIDDEN, SYSTEM_ERROR, Admin, error, granted_user, ok, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

NOT_FOUND = error(1_001_002_000, "API 错误日志不存在")
PROCESSED = error(1_001_002_001, "API 错误日志已处理")


def marker() -> str:
    return "it-apilog-" + secrets.token_hex(6)


async def request(env: Env, admin: Admin, method: str, path: str, agent: str, **kwargs: Any) -> dict[str, Any]:
    headers = {**bearer(admin.token, admin.tenant_id), "User-Agent": agent, **kwargs.pop("headers", {})}
    response = await env.client.request(method, path, headers=headers, **kwargs)
    await env.app.state.api_log_dispatcher.drain()
    result: dict[str, Any] = response.json()
    return result


async def rows(env: Env, table: str, agent: str) -> list[dict[str, Any]]:
    async with env.db.session() as session:
        result = await session.execute(text(f"SELECT * FROM {table} WHERE user_agent = :a ORDER BY id"), {"a": agent})
        return [dict(row) for row in result.mappings()]


async def test_access_and_error_logs_written(env: Env) -> None:
    admin = await super_admin(env)
    agent = marker()
    body = await request(env, admin, "GET", INFO + "?x=1&x=2&token=t", agent)
    assert body["code"] == 0
    (access,) = await rows(env, "infra_api_access_log", agent)
    assert {
        key: access[key]
        for key in (
            "user_id",
            "user_type",
            "application_name",
            "request_method",
            "request_url",
            "request_params",
            "operate_module",
            "operate_name",
            "operate_type",
            "result_code",
            "result_msg",
            "creator",
            "tenant_id",
            "response_body",
        )
    } == {
        "user_id": admin.user_id,
        "user_type": 2,
        "application_name": "yudao-server",
        "request_method": "GET",
        "request_url": INFO,
        "request_params": '{"query":"{\\"x\\":\\"1,2\\"}","body":null}',
        "operate_module": "管理后台 - 认证",
        "operate_name": "获取登录用户的权限信息",
        "operate_type": 1,
        "result_code": 0,
        "result_msg": env.empty,
        # 访问日志在 Spring Security 外层提交，登录用户已清空：DefaultDBFieldHandler 不填，MyBatis-Plus 按 NULL 写入
        # （Java 9be291b8 实跑同为 NULL，output/shared-e2e/full/jrun.x142vT/result:364）
        "creator": None,
        "tenant_id": admin.tenant_id,
        "response_body": None,
    }
    assert access["end_time"] >= access["begin_time"] and access["duration"] >= 0

    # ids= 空集合：Java selectByIds 生成 IN () 语法错误，按系统异常返回并写错误日志
    agent = marker()
    path = "/admin-api/infra/config/delete-list?ids=&password=p"
    assert await request(env, admin, "DELETE", path, agent) == SYSTEM_ERROR
    (failed,) = await rows(env, "infra_api_error_log", agent)
    stack = failed.pop("exception_stack_trace")
    assert stack.startswith("app.infra.config.service.SelectByIdsEmptyError: ") and "\n\tat " in stack
    assert {
        key: failed[key]
        for key in (
            "user_id",
            "user_type",
            "request_method",
            "request_url",
            "request_params",
            "exception_name",
            "exception_message",
            "exception_root_cause_message",
            "exception_class_name",
            "exception_file_name",
            "exception_method_name",
            "process_status",
            "process_user_id",
            "creator",
            "tenant_id",
        )
    } == {
        "user_id": admin.user_id,
        "user_type": 2,
        "request_method": "DELETE",
        "request_url": "/admin-api/infra/config/delete-list",
        "request_params": '{"query":{"ids":""},"body":null}',
        "exception_name": "app.infra.config.service.SelectByIdsEmptyError",
        "exception_message": "SelectByIdsEmptyError: ConfigServiceImpl#deleteConfigList selectByIds 空集合",
        "exception_root_cause_message": "SelectByIdsEmptyError: ConfigServiceImpl#deleteConfigList selectByIds 空集合",
        "exception_class_name": "app.infra.config.service.ConfigService",
        "exception_file_name": "service.py",
        "exception_method_name": "delete_config_list",
        "process_status": 0,
        "process_user_id": 0,
        "creator": str(admin.user_id),
        "tenant_id": admin.tenant_id,
    }
    assert failed["exception_line_number"] > 0
    (access,) = await rows(env, "infra_api_access_log", agent)
    assert (access["result_code"], access["result_msg"], access["operate_type"], access["operate_name"]) == (
        500,
        "系统异常",
        4,
        "批量删除参数配置",
    )


async def test_json_body_sanitized_and_family_keys(env: Env) -> None:
    admin = await super_admin(env)
    agent, secret = marker(), "it-secret-" + secrets.token_hex(4)
    body = {"category": "it", "name": "it", "key": "it.apilog." + secrets.token_hex(4), "value": secret}
    body |= {"visible": False, "nested": {"token": 1, "keep": [1.0, 1e7]}}
    out = await request(env, admin, "POST", "/admin-api/infra/config/create", agent, json=body)
    assert out["code"] == 0, out
    (access,) = await rows(env, "infra_api_access_log", agent)
    params = json.loads(access["request_params"])
    assert params["query"] is None
    # 键序不变，浮点按 Java Double.toString；参数配置的 value 有意不记
    assert params["body"] == (
        '{"category":"it","name":"it","key":"' + body["key"] + '","visible":false,"nested":{"keep":[1.0,1.0E7]}}'
    )
    assert secret not in access["request_params"]


async def test_overlong_columns_follow_mysql_strict(env: Env) -> None:
    admin = await super_admin(env)
    kept, spaced, dropped, long_params = marker(), marker(), marker(), marker()
    full = "1" * env.width(50)
    for agent, ip in ((kept, full), (spaced, full + "  "), (dropped, full + " 2")):
        out = await request(env, admin, "GET", INFO, agent, headers={"X-Forwarded-For": ip})
        assert out["code"] == 0
    assert [row["user_ip"] for row in await rows(env, "infra_api_access_log", kept)] == [full]
    # 超出列宽的部分只有空白：MySQL strict 截掉并告警、PostgreSQL 按 SQL 标准截掉，照常写入；有其它字符：
    # 写库失败、这条丢失（与 Java 一致）。Oracle 对任何超长内容都报 ORA-12899，只有空白也丢失
    stored = [] if env.db.kind == ORACLE else [full]
    assert [row["user_ip"] for row in await rows(env, "infra_api_access_log", spaced)] == stored
    assert await rows(env, "infra_api_access_log", dropped) == []
    out = await request(
        env, admin, "POST", "/admin-api/infra/config/create", long_params, json={"category": "x" * 9000}
    )
    assert out["code"] == 400
    (access,) = await rows(env, "infra_api_access_log", long_params)
    assert (len(access["request_params"]), access["request_params"][-3:]) == (8000, "...")


async def test_admin_query_update_status_and_tenant_isolation(env: Env) -> None:
    admin = await super_admin(env)
    agent = marker()
    assert await request(env, admin, "DELETE", "/admin-api/infra/config/delete-list?ids=", agent) == SYSTEM_ERROR
    (failed,) = await rows(env, "infra_api_error_log", agent)
    (access,) = await rows(env, "infra_api_access_log", agent)
    log_id, access_id = failed["id"], access["id"]

    got = (await admin.call("GET", "/infra/api-error-log/get", id=log_id))["data"]
    assert (got["id"], got["processStatus"], got["processTime"], got["processUserId"], got["userAgent"]) == (
        log_id,
        0,
        None,
        0,
        agent,
    )
    assert isinstance(got["exceptionTime"], int)
    page = (
        await admin.call(
            "GET",
            "/infra/api-error-log/page",
            pageNo=1,
            pageSize=10,
            requestUrl="config/delete-list",
            processStatus=0,
            userId=admin.user_id,
        )
    )["data"]
    assert [item["id"] for item in page["list"]] == [log_id]
    got = (await admin.call("GET", "/infra/api-access-log/get", id=access_id))["data"]
    assert (got["id"], got["resultCode"], got["operateType"], got["responseBody"]) == (access_id, 500, 4, None)
    page = (
        await admin.call(
            "GET",
            "/infra/api-access-log/page",
            pageNo=1,
            pageSize=200,
            resultCode=500,
            duration=0,
            requestUrl="config/delete-list",
        )
    )["data"]
    assert [item["id"] for item in page["list"]] == [access_id]

    update = "/infra/api-error-log/update-status"
    assert await admin.call("PUT", update, id=log_id) == error(400, "请求参数缺失:processStatus")
    assert await admin.call("PUT", update, id=999_999_999, processStatus=1) == NOT_FOUND
    # 处理状态的取值不校验。PUT 表单由 FormContentFilter 读成参数（各段去首尾空白、丢弃空段），与查询串合并；
    # 访问日志的参数同样含表单参数，敏感键照常删除
    form_agent = marker()
    form_body = b" processStatus=99 &&password=p"
    form_headers = {"Content-Type": "application/x-www-form-urlencoded"}
    path = f"/admin-api{update}?id={log_id}"
    assert await request(env, admin, "PUT", path, form_agent, content=form_body, headers=form_headers) == ok(True)
    (form_access,) = await rows(env, "infra_api_access_log", form_agent)
    query = json.loads(form_access["request_params"])["query"]
    assert json.loads(query) == {"id": str(log_id), "processStatus": "99"}
    assert await admin.call("PUT", update, id=log_id, processStatus=1) == PROCESSED
    got = (await admin.call("GET", "/infra/api-error-log/get", id=log_id))["data"]
    assert (got["processStatus"], got["processUserId"]) == (99, admin.user_id)
    assert isinstance(got["processTime"], int)
    (row,) = await rows(env, "infra_api_error_log", agent)
    assert row["updater"] == str(admin.user_id)

    # 两张表按租户：其它租户的管理员看不到、改不了
    other = await super_admin(env)
    assert await other.call("GET", "/infra/api-error-log/get", id=log_id) == ok(None)
    assert await other.call("GET", "/infra/api-access-log/get", id=access_id) == ok(None)
    assert await other.call("PUT", update, id=log_id, processStatus=1) == NOT_FOUND
    page = (await other.call("GET", "/infra/api-error-log/page", pageNo=1, pageSize=200))["data"]
    assert log_id not in [item["id"] for item in page["list"]]


async def test_permission_codes_and_parameter_order(env: Env) -> None:
    admin = await super_admin(env)
    reader = await granted_user(env, admin.tenant_id, ("infra:api-access-log:query",))
    assert (await reader.call("GET", "/infra/api-access-log/page", pageNo=1, pageSize=10))["code"] == 0
    assert await reader.call("GET", "/infra/api-error-log/get", id=1) == FORBIDDEN
    assert await reader.call("PUT", "/infra/api-error-log/update-status", id=1, processStatus=1) == FORBIDDEN
    # 参数错误先于权限判定
    assert await reader.call("GET", "/infra/api-error-log/page", pageNo=1, pageSize=201) == error(
        400, "请求参数不正确:每页条数最大值为 200"
    )
    assert await reader.call("GET", "/infra/api-error-log/get") == error(400, "请求参数缺失:id")
