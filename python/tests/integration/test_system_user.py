"""System 用户管理与个人中心的真库集成：真实 MySQL 或 PostgreSQL 与 Redis，经 ASGI 进程内调用路由。

覆盖：用户 CRUD 与业务错误码、用户岗位关联与 post_ids 的 HashSet 顺序、操作日志（创建/更新差异/重置密码/删除）、
禁用与删除时吊销令牌（数据库与 Redis 缓存）、管理员不能禁用删除、账号额度、分页筛选（部门含子部门、角色）、
数据权限（本人、部门）、@InDict 校验、个人中心、两租户隔离、批量删除的 null 成员。
"""

from __future__ import annotations

from typing import Any

import pytest

from app.framework.common.util.collection import dump_long_set, hash_set_order

from .conftest import Env
from .test_auth_flow import login
from .test_system_admin import (
    FORBIDDEN,
    SYSTEM_ERROR,
    Admin,
    dept_body,
    error,
    granted_user,
    ok,
    suffix,
    super_admin,
)

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


def user_body(username: str, **extra: Any) -> dict[str, Any]:
    return {"username": username, "nickname": "测试", "password": "123456", **extra}


async def user_logs(env: Env, tenant_id: int, biz_id: int) -> list[tuple[Any, ...]]:
    rows = await env.sql(
        "SELECT sub_type, action FROM system_operate_log WHERE tenant_id = :t AND type = 'SYSTEM 用户' "
        "AND biz_id = :b ORDER BY id",
        t=tenant_id,
        b=biz_id,
    )
    return [tuple(row) for row in rows]


async def user_posts(env: Env, user_id: int) -> list[int]:
    rows = await env.sql(
        "SELECT post_id FROM system_user_post WHERE user_id = :u AND deleted = 0 ORDER BY post_id", u=user_id
    )
    return [int(row[0]) for row in rows]


async def create_post(admin: Admin, name: str, status: int = 0) -> int:
    return await admin.created(
        "/system/post/create", {"name": name, "code": "it_" + suffix(), "sort": 0, "status": status}
    )


async def test_user_crud_posts_and_operate_logs(env: Env) -> None:
    admin = await super_admin(env)
    tag = suffix()
    dept = await admin.created("/system/dept/create", dept_body("用户部门" + tag))
    post_a, post_b = await create_post(admin, "岗位A" + tag), await create_post(admin, "岗位B" + tag)
    username = "u" + tag
    body = user_body(
        username,
        remark="备注",
        deptId=dept,
        postIds=[post_b, post_a],
        email=f"{username}@example.com",
        mobile="15601691300",
        sex=1,
        avatar="https://a.com/x.png",
    )
    user_id = await admin.created("/system/user/create", body)
    # post_ids 列按 HashSet 顺序；用户岗位关联表逐行插入
    (stored,) = (await env.sql("SELECT post_ids FROM system_users WHERE id = :id", id=user_id))[0]
    assert stored == dump_long_set([post_b, post_a])
    assert await user_posts(env, user_id) == sorted([post_a, post_b])

    got = (await admin.call("GET", "/system/user/get", id=user_id))["data"]
    assert list(got) == [
        "id",
        "username",
        "nickname",
        "remark",
        "deptId",
        "deptName",
        "postIds",
        "email",
        "mobile",
        "sex",
        "avatar",
        "status",
        "loginIp",
        "loginDate",
        "createTime",
    ]
    assert (got["deptName"], got["status"], got["sex"], sorted(got["postIds"])) == (
        "用户部门" + tag,
        0,
        1,
        sorted([post_a, post_b]),
    )

    # 唯一性与岗位校验
    assert await admin.call("POST", "/system/user/create", user_body(username)) == error(1002003000, "用户账号已经存在")
    duplicate = user_body("v" + tag, mobile="15601691300")
    assert await admin.call("POST", "/system/user/create", duplicate) == error(1002003001, "手机号已经存在")
    duplicate = user_body("v" + tag, email=f"{username}@example.com")
    assert await admin.call("POST", "/system/user/create", duplicate) == error(1002003002, "邮箱已经存在")
    assert await admin.call("POST", "/system/user/create", user_body("v" + tag, postIds=[None])) == error(
        1002005000, "当前岗位不存在"
    )
    assert await admin.call("POST", "/system/user/create", user_body("v" + tag, password=None)) == error(
        400, "请求参数不正确:密码不能为空"
    )

    # 修改：差异按属性名排序；岗位显示岗位名、性别显示字典标签
    update = {**body, "id": user_id, "nickname": "测试2", "postIds": [post_b], "sex": 2}
    update.pop("password")
    assert await admin.call("PUT", "/system/user/update", update) == ok(True)
    assert await user_posts(env, user_id) == [post_b]
    assert await env.sql("SELECT post_ids, nickname FROM system_users WHERE id = :id", id=user_id) == [
        (f"[{post_b}]", "测试2")
    ]
    reset = {"id": user_id, "password": "654321"}
    assert await admin.call("PUT", "/system/user/update-password", reset) == ok(True)
    assert await admin.call("DELETE", "/system/user/delete", id=user_id) == ok(True)
    assert await user_logs(env, admin.tenant_id, user_id) == [
        ("创建用户", "创建了用户【测试】"),
        (
            "更新用户",
            f"更新了用户【测试】: 【用户昵称】从【测试】修改为【测试2】；【岗位】删除了【岗位A{tag}】；"
            "【用户性别】从【男】修改为【女】",
        ),
        ("重置用户密码", "重置了用户【测试2】的密码"),
        ("删除用户", "删除了用户【测试2】"),
    ]
    # deleteById 补 updater；用户岗位按条件删除
    assert await env.sql("SELECT deleted + 0, updater FROM system_users WHERE id = :id", id=user_id) == [
        (1, str(admin.user_id))
    ]
    assert await user_posts(env, user_id) == []
    assert await admin.call("GET", "/system/user/get", id=user_id) == ok(None)
    assert await admin.call("PUT", "/system/user/update", update) == error(1002003003, "用户不存在")

    # 缺少编号：旧用户为 null，updateById 不更新；只要昵称或头像非 null，变化检查读旧用户 NPE，按系统异常返回；
    # 两者都为 null 时返回成功；都不改用户、不记日志。带岗位时先插入 user_id 为 0 的行（每次请求都再插入），出错时回滚
    (last_log,) = (await env.sql("SELECT COALESCE(MAX(id), 0) FROM system_operate_log"))[0]
    no_id = {"username": "nid" + tag, "password": "123456"}
    assert await admin.call("PUT", "/system/user/update", {**no_id, "nickname": "无编号"}) == SYSTEM_ERROR
    assert await admin.call("PUT", "/system/user/update", {**no_id, "avatar": "https://example.invalid/a.png"}) == (
        SYSTEM_ERROR
    )
    assert await admin.call("PUT", "/system/user/update", no_id) == ok(True)

    async def orphan_posts() -> list[tuple[Any, ...]]:
        rows = await env.sql(
            "SELECT user_id, post_id, tenant_id, creator FROM system_user_post "
            "WHERE post_id IN (:a, :b) AND user_id = 0 ORDER BY id",
            a=post_a,
            b=post_b,
        )
        return [tuple(row) for row in rows]

    with_posts = {**no_id, "postIds": [post_b, post_a, post_b]}
    for extra in ({"nickname": "无编号"}, {"nickname": ""}, {"avatar": "https://example.invalid/a.png"}):
        assert await admin.call("PUT", "/system/user/update", {**with_posts, **extra}) == SYSTEM_ERROR
    assert await admin.call("PUT", "/system/user/update", {**no_id, "postIds": []}) == ok(True)
    assert await orphan_posts() == []
    inserted = [(0, post, admin.tenant_id, str(admin.user_id)) for post in hash_set_order([post_b, post_a])]
    for times in (1, 2):
        assert await admin.call("PUT", "/system/user/update", with_posts) == ok(True)
        assert await orphan_posts() == inserted * times
    assert await env.sql("SELECT id FROM system_users WHERE username = :u", u=no_id["username"]) == []
    assert await env.sql("SELECT id FROM system_operate_log WHERE id > :id", id=last_log) == []


async def test_status_delete_revoke_tokens_and_admin_guard(env: Env) -> None:
    admin = await super_admin(env)
    tag = suffix()
    password = "Pw" + tag
    user_id = await admin.created("/system/user/create", user_body("s" + tag, password=password))
    body = await login(env, admin.tenant_id, "s" + tag, password)
    assert body["code"] == 0, body
    token = body["data"]["accessToken"]
    member = Admin(env, admin.tenant_id, user_id, token)
    assert (await member.call("GET", "/system/user/profile/get"))["code"] == 0
    redis = env.resources.redis
    assert await redis.exists("oauth2_access_token:" + token)

    # @InDict(common_status)：字典外的值在权限判定前报错
    assert await admin.call("PUT", "/system/user/update-status", {"id": user_id, "status": 2}) == error(
        400, "请求参数不正确:修改状态必须是 [0, 1]"
    )
    assert await admin.call("PUT", "/system/user/update-status", {"id": user_id, "status": 1}) == ok(True)
    assert await env.sql("SELECT deleted + 0 FROM system_oauth2_access_token WHERE access_token = :t", t=token) == [
        (1,)
    ]
    assert not await redis.exists("oauth2_access_token:" + token)
    assert (await member.call("GET", "/system/user/profile/get"))["code"] == 401
    login_body = await login(env, admin.tenant_id, "s" + tag, password)
    assert (login_body["code"], login_body["msg"]) == (1002000001, "登录失败，账号被禁用")

    # 管理员不能禁用、删除
    assert await admin.call("PUT", "/system/user/update-status", {"id": admin.user_id, "status": 1}) == error(
        1002003012, "超级管理员或租户管理员账号不能禁用"
    )
    assert await admin.call("DELETE", "/system/user/delete", id=admin.user_id) == error(
        1002003013, "超级管理员或租户管理员账号不能删除"
    )
    tenant_admin = await admin.created("/system/user/create", user_body("t" + tag))
    await env.grant_role(tenant_admin, await env.create_role(admin.tenant_id, "tenant_admin"), admin.tenant_id)
    assert await admin.call("DELETE", "/system/user/delete-list", ids=f"{user_id},{tenant_admin}") == error(
        1002003013, "超级管理员或租户管理员账号不能删除"
    )

    # 启用后重新登录，删除时吊销令牌；批量删除含 null 成员整体回滚
    assert await admin.call("PUT", "/system/user/update-status", {"id": user_id, "status": 0}) == ok(True)
    body = await login(env, admin.tenant_id, "s" + tag, password)
    token = body["data"]["accessToken"]
    other = await admin.created("/system/user/create", user_body("o" + tag))
    assert await admin.call("DELETE", "/system/user/delete-list", ids=f"{other},,{user_id}") == SYSTEM_ERROR
    assert await env.sql("SELECT deleted + 0 FROM system_users WHERE id = :id", id=other) == [(0,)]
    assert await admin.call("DELETE", "/system/user/delete-list", ids=f"{user_id},{other},{user_id}") == ok(True)
    assert await env.sql(
        "SELECT COUNT(*) FROM system_users WHERE id IN (:a, :b) AND deleted = 1", a=user_id, b=other
    ) == [(2,)]
    assert not await redis.exists("oauth2_access_token:" + token)
    assert await env.sql(
        "SELECT deleted + 0 FROM system_oauth2_refresh_token WHERE refresh_token = :t", t=body["data"]["refreshToken"]
    ) == [(1,)]


async def test_account_count_page_filters_and_data_scope(env: Env) -> None:
    admin = await super_admin(env)
    tag = suffix()
    root = await admin.created("/system/dept/create", dept_body("根" + tag))
    child = await admin.created("/system/dept/create", dept_body("子" + tag, parent_id=root))
    other_dept = await admin.created("/system/dept/create", dept_body("外" + tag))
    in_root = await admin.created("/system/user/create", user_body("a" + tag, deptId=root, mobile="13800000001"))
    in_child = await admin.created("/system/user/create", user_body("b" + tag, deptId=child))
    outside = await admin.created("/system/user/create", user_body("c" + tag, deptId=other_dept))

    page = (await admin.call("GET", "/system/user/page", deptId=root, pageSize=10))["data"]
    assert ([item["id"] for item in page["list"]], page["total"]) == ([in_child, in_root], 2)
    page = (await admin.call("GET", "/system/user/page", mobile="1380000000", pageSize=10))["data"]
    assert [item["id"] for item in page["list"]] == [in_root]
    role_id = await env.create_role(admin.tenant_id, "it_page_" + tag)
    assert (await admin.call("GET", "/system/user/page", roleId=role_id))["data"] == {"list": [], "total": 0}
    await env.grant_role(outside, role_id, admin.tenant_id)
    page = (await admin.call("GET", "/system/user/page", roleId=role_id))["data"]
    assert [item["id"] for item in page["list"]] == [outside]
    assert await admin.call("GET", "/system/user/page", pageSize=201) == error(
        400, "请求参数不正确:每页条数最大值为 200"
    )

    listed = await admin.call("GET", "/system/user/list", ids=f"{in_root},,{outside}")
    assert [item["id"] for item in listed["data"]] == [in_root, outside]
    simple = (await admin.call("GET", "/system/user/simple-list", deptId=child))["data"]
    assert simple == [
        {"id": in_child, "nickname": "测试", "avatar": env.empty, "sex": 0, "deptId": child, "deptName": "子" + tag}
    ]
    assert (await admin.call("GET", "/system/user/list-by-nickname", nickname=" \t"))["data"] == []
    assert await admin.call("GET", "/system/user/list-by-nickname") == error(400, "请求参数缺失:nickname")

    # 数据权限：本部门用户只看到本部门与自己
    scoped = await granted_user(
        env, admin.tenant_id, ("system:user:query", "system:user:update"), data_scope=3, dept_id=root
    )
    page = (await scoped.call("GET", "/system/user/page", pageSize=50))["data"]
    assert sorted(item["id"] for item in page["list"]) == sorted([in_root, scoped.user_id])
    assert await scoped.call("GET", "/system/user/get", id=outside) == ok(None)
    # 范围外的用户：存在性校验受数据权限约束，报「用户不存在」；没有删除权限码时 403
    status = {"id": outside, "status": 1}
    assert await scoped.call("PUT", "/system/user/update-status", status) == error(1002003003, "用户不存在")
    assert await scoped.call("DELETE", "/system/user/delete", id=in_root) == FORBIDDEN

    # 账号额度：计数达到额度时拒绝
    counted = await env.sql("SELECT COUNT(*) FROM system_users WHERE tenant_id = :t AND deleted = 0", t=admin.tenant_id)
    (count,) = counted[0]
    await env.sql("UPDATE system_tenant SET account_count = :c WHERE id = :t", c=count, t=admin.tenant_id)
    assert await admin.call("POST", "/system/user/create", user_body("d" + tag)) == error(
        1002003008, f"创建用户失败，原因：超过租户最大租户配额({count})！"
    )


async def test_profile_and_tenant_isolation(env: Env) -> None:
    admin = await super_admin(env)
    other = await super_admin(env)
    tag = suffix()
    dept = await admin.created("/system/dept/create", dept_body("个人" + tag))
    post_id = await create_post(admin, "个人岗位" + tag)
    await env.sql(
        "UPDATE system_users SET dept_id = :d, post_ids = :p WHERE id = :u", d=dept, p=f"[{post_id}]", u=admin.user_id
    )
    profile = (await admin.call("GET", "/system/user/profile/get"))["data"]
    assert profile["dept"] == {"id": dept, "name": "个人" + tag, "parentId": 0}
    assert profile["posts"] == [{"id": post_id, "name": "个人岗位" + tag}]
    assert [role["name"] for role in profile["roles"]] == ["it 超级管理员"]

    update = {"nickname": "新昵称", "mobile": "13900000000", "avatar": "not-url"}
    assert await admin.call("PUT", "/system/user/profile/update", update) == error(
        400, "请求参数不正确:头像地址格式不正确"
    )
    update["avatar"] = "https://a.com/b.png"
    assert await admin.call("PUT", "/system/user/profile/update", update) == ok(True)
    assert await env.sql("SELECT nickname, mobile, updater FROM system_users WHERE id = :u", u=admin.user_id) == [
        ("新昵称", "13900000000", str(admin.user_id))
    ]
    wrong = {"oldPassword": "wrong-pw", "newPassword": "abcd1234"}
    assert await admin.call("PUT", "/system/user/profile/update-password", wrong) == error(
        1002003005, "用户密码校验失败"
    )

    # 两租户隔离：另一租户看不到、改不了本租户的用户；同名账号可在各自租户创建
    user_id = await admin.created("/system/user/create", user_body("i" + tag))
    assert await other.call("GET", "/system/user/get", id=user_id) == ok(None)
    assert await other.call("DELETE", "/system/user/delete", id=user_id) == error(1002003003, "用户不存在")
    assert (await other.call("POST", "/system/user/create", user_body("i" + tag)))["code"] == 0
    page = (await other.call("GET", "/system/user/page", username="i" + tag))["data"]
    assert page["total"] == 1 and page["list"][0]["id"] != user_id
    assert await user_logs(env, other.tenant_id, user_id) == []
