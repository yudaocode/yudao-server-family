"""System 通知公告与站内信的真库集成：真实 MySQL 或 PostgreSQL 与 Redis，经 ASGI 进程内调用路由。

覆盖：公告 CRUD、status 列默认值与 content NOT NULL、按编号删除补 updater/update_time、两租户隔离；站内信模板忽略租户、
参数名解析与写库、编码查重遇到多行按系统异常；发送时 templateParams 的写库 JSON 与响应原文（Long 超出安全范围写字符串、
Double 按 Java 文本、BigInteger 写数字）、站内信按租户写入与隔离；我的站内信的未读列表与计数、标记已读只改自己的
未读消息、空集合按系统异常；参数校验先于权限。HTTP 黑盒用例在 e2e/python/test_system_notify.py。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from .conftest import Env
from .test_auth_flow import bearer
from .test_system_admin import FORBIDDEN, SYSTEM_ERROR, Admin, error, granted_user, ok, suffix, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

NOTICE_NOT_FOUND = error(1_002_008_001, "当前通知公告不存在")
OLD = datetime(2000, 1, 1)


def template_body(code: str, content: str, **overrides: Any) -> dict[str, Any]:
    return {"name": "it 模板", "code": code, "type": 1, "nickname": "it", "content": content, "status": 0, **overrides}


async def test_notice_crud_defaults_and_tenant_isolation(env: Env) -> None:
    admin = await super_admin(env)
    other = await super_admin(env)
    title = "it 公告 " + suffix()
    notice_id = await admin.created("/system/notice/create", {"title": title, "type": 1, "content": "c"})
    got = (await admin.call("GET", "/system/notice/get", id=notice_id))["data"]
    assert list(got) == ["id", "title", "type", "content", "status", "createTime"]
    assert (got["title"], got["status"]) == (title, 0)
    # content 为 null：插入时不写该列，违反 NOT NULL
    assert await admin.call("POST", "/system/notice/create", {"title": "t", "type": 1}) == SYSTEM_ERROR
    # 更新只写非 null 的字段；id 为 null 不更新任何行
    assert await admin.call("PUT", "/system/notice/update", {"id": notice_id, "title": title, "type": 2}) == ok(True)
    assert await admin.call("PUT", "/system/notice/update", {"title": "不会写入", "type": 1}) == ok(True)
    assert await env.sql("SELECT type, content, tenant_id FROM system_notice WHERE id = :id", id=notice_id) == [
        (2, "c", admin.tenant_id)
    ]

    # 另一租户看不到、删不掉
    assert await other.call("GET", "/system/notice/get", id=notice_id) == ok(None)
    assert await other.call("DELETE", "/system/notice/delete", id=notice_id) == NOTICE_NOT_FOUND
    assert (await other.call("GET", "/system/notice/page", title=title))["data"] == {"list": [], "total": 0}
    assert await other.call("DELETE", "/system/notice/delete-list", ids=str(notice_id)) == ok(True)
    assert (await admin.call("GET", "/system/notice/page", title=title))["data"]["total"] == 1

    await env.sql(
        "UPDATE system_notice SET updater = 'it-old', update_time = :old WHERE id = :id", old=OLD, id=notice_id
    )
    assert await admin.call("DELETE", "/system/notice/delete", id=notice_id) == ok(True)
    assert await env.sql(
        "SELECT deleted + 0, updater, CASE WHEN update_time > :old THEN 1 ELSE 0 END FROM system_notice WHERE id = :id",
        old=OLD,
        id=notice_id,
    ) == [(1, str(admin.user_id), 1)]


async def test_template_ignores_tenant_and_params_column(env: Env) -> None:
    admin = await super_admin(env)
    other = await super_admin(env)
    code = "it_tpl_" + suffix()
    template_id = await admin.created("/system/notify-template/create", template_body(code, "你好 {name}{a\nb}{\t}"))
    assert await env.sql("SELECT params FROM system_notify_template WHERE id = :id", id=template_id) == [
        ('["name","\\t"]',)
    ]
    # 模板不分租户：另一租户能读到，编码查重同样生效
    got = (await other.call("GET", "/system/notify-template/get", id=template_id))["data"]
    assert (got["code"], got["params"]) == (code, ["name", "\t"])
    assert await other.call("POST", "/system/notify-template/create", template_body(code, "x")) == error(
        1_002_026_001, f"已经存在编码为【{code}】的站内信模板"
    )
    # 库里同编码有多行未删除的模板（只能由直接写库产生）：selectByCode 按系统异常，不写库
    await env.insert(
        "INSERT INTO system_notify_template (name, code, type, nickname, content, params, status) "
        "VALUES ('dup', :c, 1, 'it', 'x', '[]', 0)",
        c=code,
    )
    assert await admin.call("POST", "/system/notify-template/create", template_body(code, "x")) == SYSTEM_ERROR
    send = {"userId": 1, "userType": 2, "templateCode": code, "templateParams": {"name": "n"}}
    assert await admin.call("POST", "/system/notify-template/send-notify", send) == SYSTEM_ERROR


async def test_send_wire_format_and_message_tenant(env: Env) -> None:
    admin = await super_admin(env)
    other = await super_admin(env)
    code = "it_send_" + suffix()
    await admin.created("/system/notify-template/create", template_body(code, "{a}|{b}|{c}|{d}", type=7))
    # 原样发送 JSON 文本：带重复的键、保留数字写法
    params = (
        '{"a": 9007199254740993, "b": 1.50, "c": 9223372036854775808, "d": {"x": [1e2, null]}, "a": 9007199254740991}'
    )
    body = '{"userId": 42, "userType": 3, "templateCode": "' + code + '", "templateParams": ' + params + "}"
    response = await env.client.post(
        "/admin-api/system/notify-template/send-notify",
        content=body.encode(),
        headers={**bearer(admin.token, admin.tenant_id), "Content-Type": "application/json"},
    )
    sent = response.json()
    assert sent["code"] == 0, sent
    stored = '{"a":"9007199254740991","b":1.5,"c":9223372036854775808,"d":{"x":[100.0,null]}}'
    assert await env.sql(
        "SELECT user_id, user_type, template_type, template_content, template_params, "
        f"CASE WHEN read_status = {env.flag(True)} THEN 1 ELSE 0 END, tenant_id "
        "FROM system_notify_message WHERE id = :id",
        id=sent["data"],
    ) == [(42, 2, 7, "9007199254740991|1.5|9223372036854775808|{x=[100.0, null]}", stored, 0, admin.tenant_id)]
    raw = await env.client.get(
        "/admin-api/system/notify-message/get",
        params={"id": sent["data"]},
        headers=bearer(admin.token, admin.tenant_id),
    )
    assert '"templateParams":' + stored + "," in raw.text
    # 站内信按租户隔离
    assert await other.call("GET", "/system/notify-message/get", id=sent["data"]) == ok(None)
    assert (await other.call("GET", "/system/notify-message/page", userId=42))["data"] == {"list": [], "total": 0}


async def test_my_messages_unread_and_read(env: Env) -> None:
    admin = await super_admin(env)
    user = await granted_user(env, admin.tenant_id, ())
    code = "it_my_" + suffix()
    await admin.created("/system/notify-template/create", template_body(code, "第 {n} 条"))

    async def send(user_id: int, user_type: int, n: int) -> int:
        payload = {"userId": user_id, "userType": user_type, "templateCode": code, "templateParams": {"n": n}}
        result = await admin.call("POST", "/system/notify-template/send-notify", payload)
        assert result["code"] == 0, result
        return int(result["data"])

    ids = [await send(user.user_id, 2, n) for n in range(3)]
    member = await send(user.user_id, 1, 9)
    others = await send(admin.user_id, 2, 8)

    assert await user.call("GET", "/system/notify-message/get-unread-count") == ok(3)
    listed = (await user.call("GET", "/system/notify-message/get-unread-list", size=2))["data"]
    assert [item["id"] for item in listed] == [ids[2], ids[1]]
    assert listed[0]["templateParams"] == {"n": 2} and listed[0]["readTime"] is None
    assert await user.call("GET", "/system/notify-message/get-unread-list", size=0) == ok([])
    assert await user.call("GET", "/system/notify-message/get-unread-list", size=-1) == SYSTEM_ERROR

    # 只改自己的未读消息；别人的编号、会员消息与 null 成员匹配不到行；空集合按系统异常
    ids_param = f"{ids[0]},,{member},{others}"
    assert await user.call("PUT", "/system/notify-message/update-read", ids=ids_param) == ok(True)
    assert await user.call("PUT", "/system/notify-message/update-read", ids="") == SYSTEM_ERROR
    rows = await env.sql(
        f"SELECT id, CASE WHEN read_status = {env.flag(True)} THEN 1 ELSE 0 END, "
        "CASE WHEN read_time IS NOT NULL THEN 1 ELSE 0 END, updater FROM system_notify_message "
        "WHERE id IN (:a, :b, :c) ORDER BY id",
        a=ids[0],
        b=member,
        c=others,
    )
    assert [tuple(row) for row in rows] == [
        (ids[0], 1, 1, str(user.user_id)),
        (member, 0, 0, str(admin.user_id)),
        (others, 0, 0, str(admin.user_id)),
    ]
    read = (await user.call("GET", "/system/notify-message/my-page", readStatus="true"))["data"]
    assert [item["id"] for item in read["list"]] == [ids[0]] and read["list"][0]["readStatus"] is True
    assert await user.call("PUT", "/system/notify-message/update-all-read") == ok(True)
    assert await user.call("GET", "/system/notify-message/get-unread-count") == ok(0)
    assert await admin.call("GET", "/system/notify-message/get-unread-count") == ok(1)


async def test_validation_before_permission(env: Env) -> None:
    admin = await super_admin(env)
    user: Admin = await granted_user(env, admin.tenant_id, ("system:notify-template:query",))
    assert await user.call("POST", "/system/notify-template/create", template_body("x", "")) == error(
        400, "请求参数不正确:模版内容不能为空"
    )
    assert await user.call("POST", "/system/notify-template/create", template_body("x", "c")) == FORBIDDEN
    assert await user.call("POST", "/system/notice/create", {"type": 1}) == error(
        400, "请求参数不正确:公告标题不能为空"
    )
    assert await user.call("POST", "/system/notice/create", {"title": "t", "type": 1, "content": "c"}) == FORBIDDEN
    assert await user.call("GET", "/system/notify-message/page") == FORBIDDEN
    send = {"userId": 1, "userType": 2, "templateCode": "x", "templateParams": "a"}
    assert await admin.call("POST", "/system/notify-template/send-notify", send) == error(
        400, "请求参数类型错误:templateParams"
    )
