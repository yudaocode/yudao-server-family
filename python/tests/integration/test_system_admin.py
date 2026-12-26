"""System 管理目录（部门、岗位、字典）与 Infra 参数配置的真库集成：真实 MySQL 或 PostgreSQL 与 Redis，经 ASGI 进程内
调用路由。

覆盖：CRUD 与业务错误码、权限码（无权 403、参数错误先于权限）、部门数据范围（本部门、本部门及以下、仅本人、自定义）、
两租户隔离（部门、岗位带租户；字典、参数配置全局共享）、逻辑删除补 updater/update_time、HTTP 参数位置（查询串、
表单体、`ids[]`、`createTime[0]`）。
"""

from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any

import pytest

from app.framework.db import ORACLE, POSTGRESQL, SQLSERVER

from .conftest import Env
from .test_auth_flow import bearer, login

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

FORBIDDEN = {"code": 403, "data": None, "msg": "没有该操作权限"}
SYSTEM_ERROR = {"code": 500, "data": None, "msg": "系统异常"}


def ok(data: Any) -> dict[str, Any]:
    return {"code": 0, "data": data, "msg": ""}


def error(code: int, msg: str) -> dict[str, Any]:
    return {"code": code, "data": None, "msg": msg}


def suffix() -> str:
    return secrets.token_hex(4)


class Admin:
    """某个租户里的一个登录用户。"""

    def __init__(self, env: Env, tenant_id: int, user_id: int, token: str) -> None:
        self.env, self.tenant_id, self.user_id, self.token = env, tenant_id, user_id, token

    async def call(
        self, method: str, path: str, body: Any = None, form: dict[str, str] | None = None, **params: Any
    ) -> dict[str, Any]:
        response = await self.env.client.request(
            method,
            "/admin-api" + path,
            params=params or None,
            json=body,
            data=form,
            headers=bearer(self.token, self.tenant_id),
        )
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    async def created(self, path: str, body: dict[str, Any]) -> int:
        result = await self.call("POST", path, body)
        assert result["code"] == 0, result
        return int(result["data"])


async def super_admin(env: Env, tenant_id: int | None = None) -> Admin:
    tenant_id = tenant_id or await env.create_tenant()
    user_id, username, password = await env.create_admin(tenant_id)
    body = await login(env, tenant_id, username, password)
    assert body["code"] == 0, body
    return Admin(env, tenant_id, user_id, body["data"]["accessToken"])


async def granted_user(
    env: Env,
    tenant_id: int,
    permissions: tuple[str, ...],
    data_scope: int = 1,
    dept_id: int | None = None,
    scope_dept_ids: str = "",
) -> Admin:
    """普通角色的用户：角色授予给定权限码对应的菜单，数据范围按参数。"""
    username, password = "it" + secrets.token_hex(5), "Pw" + secrets.token_hex(5)
    user_id = await env.create_user(tenant_id, username, password)
    if dept_id is not None:
        await env.sql("UPDATE system_users SET dept_id = :d WHERE id = :u", d=dept_id, u=user_id)
    role_id = await env.create_role(tenant_id, "it_" + suffix())
    await env.sql(
        "UPDATE system_role SET data_scope = :s, data_scope_dept_ids = :ids WHERE id = :r",
        s=data_scope,
        ids=scope_dept_ids,
        r=role_id,
    )
    await env.grant_role(user_id, role_id, tenant_id)
    for permission in permissions:
        (menu_id,) = (await env.sql("SELECT id FROM system_menu WHERE permission = :p", p=permission))[0]
        await env.insert(
            "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES (:r, :m, :t)",
            r=role_id,
            m=menu_id,
            t=tenant_id,
        )
    body = await login(env, tenant_id, username, password)
    assert body["code"] == 0, body
    return Admin(env, tenant_id, user_id, body["data"]["accessToken"])


def dept_body(name: str, parent_id: int | None = None, sort: int = 0, status: int = 0) -> dict[str, Any]:
    return {"name": name, "parentId": parent_id, "sort": sort, "status": status}


async def test_dept_crud_tree_rules_and_delete_fill(env: Env) -> None:
    admin = await super_admin(env)
    root = await admin.created("/system/dept/create", dept_body("总部", sort=2))
    child = await admin.created("/system/dept/create", dept_body("研发", root, sort=1))
    grandchild = await admin.created("/system/dept/create", dept_body("后端", child))
    assert await admin.call("POST", "/system/dept/create", dept_body("研发", root)) == error(
        1002004000, "已经存在该名字的部门"
    )
    assert await admin.call("POST", "/system/dept/create", dept_body("x", 999999999)) == error(
        1002004001, "父级部门不存在"
    )
    update = {**dept_body("研发", root, sort=1), "id": child}
    assert await admin.call("PUT", "/system/dept/update", {**update, "parentId": child}) == error(
        1002004004, "不能设置自己为父部门"
    )
    assert await admin.call("PUT", "/system/dept/update", {**update, "parentId": grandchild}) == error(
        1002004007, "不能设置自己的子部门为父部门"
    )
    assert await admin.call("PUT", "/system/dept/update", {**update, "id": 999999999}) == error(
        1002004002, "当前部门不存在"
    )
    assert await admin.call("PUT", "/system/dept/update", {**update, "phone": "13800000000"}) == ok(True)

    got = await admin.call("GET", "/system/dept/get", id=child)
    assert list(got["data"]) == [
        "id",
        "name",
        "parentId",
        "sort",
        "leaderUserId",
        "phone",
        "email",
        "status",
        "createTime",
    ]
    assert (got["data"]["phone"], got["data"]["parentId"]) == ("13800000000", root)
    assert await admin.call("GET", "/system/dept/get", id=999999999) == ok(None)

    listed = await admin.call("GET", "/system/dept/list")
    assert [item["id"] for item in listed["data"]] == [grandchild, child, root]  # 按 sort 稳定排序
    await admin.call("PUT", "/system/dept/update", {**dept_body("后端", child, status=1), "id": grandchild})
    simple = await admin.call("GET", "/system/dept/simple-list")
    assert simple["data"] == [
        {"id": child, "name": "研发", "parentId": root},
        {"id": root, "name": "总部", "parentId": 0},
    ]
    assert await admin.call("GET", "/system/dept/list", status=1) == ok(
        [(await admin.call("GET", "/system/dept/get", id=grandchild))["data"]]
    )

    assert await admin.call("DELETE", "/system/dept/delete", id=child) == error(1002004003, "存在子部门，无法删除")
    assert await admin.call("DELETE", "/system/dept/delete", id=grandchild) == ok(True)
    rows = await env.sql("SELECT deleted + 0, updater FROM system_dept WHERE id = :id", id=grandchild)
    assert rows == [(1, str(admin.user_id))]
    assert await admin.call("DELETE", "/system/dept/delete-list", ids=f"{child},{root}") == error(
        1002004003, "存在子部门，无法删除"
    )
    # 表单体里的 ids：Spring Boot 默认启用的 FormContentFilter 把 DELETE 的表单体读成参数（Tomcat 本身只解析 POST）
    assert await admin.call("DELETE", "/system/dept/delete-list", form={"ids": str(child)}) == ok(True)
    assert await env.sql("SELECT deleted + 0 FROM system_dept WHERE id = :id", id=child) == [(1,)]
    assert await admin.call("DELETE", "/system/dept/delete-list", **{"ids[]": [root]}) == ok(True)
    assert await admin.call("DELETE", "/system/dept/delete-list", ids="") == ok(True)


async def test_dept_data_scope(env: Env) -> None:
    admin = await super_admin(env)
    a = await admin.created("/system/dept/create", dept_body("A"))
    a1 = await admin.created("/system/dept/create", dept_body("A1", a))
    b = await admin.created("/system/dept/create", dept_body("B"))
    perms = ("system:dept:query", "system:dept:delete")

    async def visible(user: Admin) -> list[int]:
        result = await user.call("GET", "/system/dept/list")
        assert result["code"] == 0, result
        return sorted(item["id"] for item in result["data"])

    dept_only = await granted_user(env, admin.tenant_id, perms, data_scope=3, dept_id=a)
    assert await visible(dept_only) == [a]
    assert await dept_only.call("GET", "/system/dept/get", id=b) == ok(None)
    assert await dept_only.call("DELETE", "/system/dept/delete-list", ids=f"{a},{b}") == error(
        1002004008, f"部门({b})不在数据权限范围内，禁止操作"
    )
    assert await dept_only.call("DELETE", "/system/dept/delete-list", ids=",") == error(
        1002004008, "部门(null)不在数据权限范围内，禁止操作"
    )
    with_child = await granted_user(env, admin.tenant_id, perms, data_scope=4, dept_id=a)
    assert await visible(with_child) == sorted([a, a1])
    custom = await granted_user(env, admin.tenant_id, perms, data_scope=2, dept_id=a1, scope_dept_ids=f"[{b}]")
    assert await visible(custom) == sorted([a1, b])
    self_only = await granted_user(env, admin.tenant_id, perms, data_scope=5, dept_id=a)
    assert await visible(self_only) == []
    all_data = await granted_user(env, admin.tenant_id, perms, data_scope=1, dept_id=a)
    assert set(await visible(all_data)) >= {a, a1, b}
    # 全部数据权限时 null 成员通过，按 id = NULL 匹配不到行
    assert await all_data.call("DELETE", "/system/dept/delete-list", ids=f"{a1},") == ok(True)


async def test_permission_codes_and_parameter_order(env: Env) -> None:
    admin = await super_admin(env)
    plain = await granted_user(env, admin.tenant_id, ())
    assert await plain.call("GET", "/system/dept/list") == FORBIDDEN
    assert await plain.call("GET", "/system/post/page") == FORBIDDEN
    assert await plain.call("GET", "/system/dict-type/page") == FORBIDDEN
    assert await plain.call("GET", "/infra/config/page") == FORBIDDEN
    # 参数绑定先于 @PreAuthorize
    assert await plain.call("DELETE", "/system/dept/delete") == error(400, "请求参数缺失:id")
    assert (await plain.call("GET", "/infra/config/page", pageSize="x"))["code"] == 400
    # 只需登录的精简列表
    for path in ("/system/dept/simple-list", "/system/post/simple-list", "/system/dict-data/simple-list"):
        assert (await plain.call("GET", path))["code"] == 0
    granted = await granted_user(env, admin.tenant_id, ("system:post:query",))
    assert (await granted.call("GET", "/system/post/page"))["code"] == 0
    assert await granted.call("POST", "/system/post/create", {"name": "p", "code": "c", "sort": 1}) == FORBIDDEN
    anonymous = await env.client.get("/admin-api/system/dept/list", headers={"tenant-id": str(admin.tenant_id)})
    assert anonymous.json() == {"code": 401, "data": None, "msg": "账号未登录"}


async def test_post_crud_page_and_tenant_isolation(env: Env) -> None:
    admin = await super_admin(env)
    other = await super_admin(env)
    tag = suffix()
    first = await admin.created(
        "/system/post/create", {"name": "p1" + tag, "code": "c1" + tag, "sort": 2, "status": 0, "remark": "r"}
    )
    second = await admin.created(
        "/system/post/create", {"name": "p2" + tag, "code": "c2" + tag, "sort": 1, "status": 0}
    )
    assert await admin.call("POST", "/system/post/create", {"name": "p1" + tag, "code": "x", "sort": 1}) == error(
        1002005002, "已经存在该名字的岗位"
    )
    assert await admin.call("POST", "/system/post/create", {"name": "x" + tag, "code": "c1" + tag, "sort": 1}) == error(
        1002005003, "已经存在该标识的岗位"
    )
    assert await admin.call("POST", "/system/post/create", {"name": "n" + tag, "code": "n" + tag, "sort": 1}) == (
        SYSTEM_ERROR
    )
    page = await admin.call("GET", "/system/post/page", code=tag, pageSize=1)
    assert page["data"]["total"] == 2 and [item["id"] for item in page["data"]["list"]] == [second]
    assert list(page["data"]["list"][0]) == ["id", "name", "code", "sort", "status", "remark", "createTime"]
    page2 = await admin.call("GET", "/system/post/page", code=tag, pageNo=2, pageSize=1)
    assert [item["id"] for item in page2["data"]["list"]] == [first]
    simple = (await admin.call("GET", "/system/post/simple-list"))["data"]
    assert [item["id"] for item in simple if item["id"] in (first, second)] == [second, first]
    await admin.call(
        "PUT", "/system/post/update", {"id": second, "name": "p2" + tag, "code": "c2" + tag, "sort": 1, "status": 1}
    )
    assert second not in [item["id"] for item in (await admin.call("GET", "/system/post/simple-list"))["data"]]

    # 另一租户看不到、改不了、删不掉
    assert await other.call("GET", "/system/post/get", id=first) == ok(None)
    assert (await other.call("GET", "/system/post/page", code=tag))["data"] == {"list": [], "total": 0}
    assert await other.call("DELETE", "/system/post/delete", id=first) == error(1002005000, "当前岗位不存在")
    assert await other.call("DELETE", "/system/post/delete-list", ids=str(first)) == ok(True)
    assert (await admin.call("GET", "/system/post/get", id=first))["data"]["id"] == first
    # 同名岗位在另一租户可以创建
    await other.created("/system/post/create", {"name": "p1" + tag, "code": "c1" + tag, "sort": 1, "status": 0})

    assert await admin.call("DELETE", "/system/post/delete-list", ids=f",{first},999999999") == ok(True)
    assert await admin.call("GET", "/system/post/get", id=first) == ok(None)
    assert await env.sql("SELECT updater FROM system_post WHERE id = :id", id=first) == [(str(admin.user_id),)]


async def test_dept_tenant_isolation(env: Env) -> None:
    admin = await super_admin(env)
    other = await super_admin(env)
    dept = await admin.created("/system/dept/create", dept_body("隔离"))
    assert await other.call("GET", "/system/dept/get", id=dept) == ok(None)
    assert dept not in [item["id"] for item in (await other.call("GET", "/system/dept/list"))["data"]]
    assert await other.call("POST", "/system/dept/create", dept_body("子", dept)) == error(1002004001, "父级部门不存在")
    assert await other.call("DELETE", "/system/dept/delete", id=dept) == error(1002004002, "当前部门不存在")
    # 带别的租户的 tenant-id 访问：越权
    response = await env.client.get("/admin-api/system/dept/list", headers=bearer(other.token, admin.tenant_id))
    assert response.json() == {"code": 403, "data": None, "msg": "您无权访问该租户的数据"}


async def test_dict_type_and_data(env: Env) -> None:
    admin = await super_admin(env)
    other = await super_admin(env)
    tag = suffix()
    type_name = "it_type_" + tag
    type_id = await admin.created("/system/dict-type/create", {"name": "类型" + tag, "type": type_name, "status": 0})
    rows = await env.sql("SELECT deleted_time FROM system_dict_type WHERE id = :id", id=type_id)
    assert str(rows[0][0]) == "1970-01-01 00:00:00"
    assert await admin.call("POST", "/system/dict-type/create", {"name": "类型" + tag, "type": "x", "status": 0}) == (
        error(1002006003, "已经存在该名字的字典类型")
    )
    assert await admin.call(
        "POST", "/system/dict-type/create", {"name": "y" + tag, "type": type_name, "status": 0}
    ) == (error(1002006004, "已经存在该类型的字典类型"))
    # 字典全局共享：另一租户也看得到
    assert (await other.call("GET", "/system/dict-type/get", id=type_id))["data"]["type"] == type_name
    page = await admin.call("GET", "/system/dict-type/page", type=type_name, **{"createTime[0]": "2000-01-01 00:00:00"})
    assert [item["id"] for item in page["data"]["list"]] == [type_id]
    assert (
        await admin.call("GET", "/system/dict-type/page", type=type_name, **{"createTime[1]": "2000-01-01 00:00:00"})
    )["data"] == {"list": [], "total": 0}

    def data(value: str, sort: int, **extra: Any) -> dict[str, Any]:
        return {"sort": sort, "label": "L" + value, "value": value, "dictType": type_name, "status": 0, **extra}

    d1 = await admin.created("/system/dict-data/create", data("1", 2, cssClass="c"))
    d2 = await admin.created("/system/dict-data/create", data("2", 1))
    assert await admin.call("POST", "/system/dict-data/create", data("1", 3)) == error(
        1002007003, "已经存在该值的字典数据"
    )
    assert await admin.call("POST", "/system/dict-data/create", {**data("3", 1), "dictType": "none_" + tag}) == error(
        1002006001, "当前字典类型不存在"
    )
    simple = [
        item
        for item in (await admin.call("GET", "/system/dict-data/simple-list"))["data"]
        if item["dictType"] == type_name
    ]
    assert [item["value"] for item in simple] == ["2", "1"]
    assert simple[1] == {"dictType": type_name, "value": "1", "label": "L1", "colorType": env.empty, "cssClass": "c"}
    # AppDictDataController：免登录、需要租户，只返回该类型下启用的数据。
    app_path = "/app-api/system/dict-data/type"
    disabled = await admin.created("/system/dict-data/create", data("3", 0, status=1))
    headers = {"tenant-id": str(other.tenant_id)}
    assert (await env.client.get(app_path, params={"type": type_name}, headers=headers)).json() == ok(
        [
            {"id": d2, "label": "L2", "value": "2", "dictType": type_name},
            {"id": d1, "label": "L1", "value": "1", "dictType": type_name},
        ]
    )
    assert (await env.client.get(app_path, params={"type": type_name})).json() == error(
        400, "请求的租户标识未传递，请进行排查"
    )
    assert (await env.client.get(app_path, headers=headers)).json()["code"] == 400
    assert (await env.client.get(app_path, headers=bearer(admin.token, admin.tenant_id))).json() == FORBIDDEN
    assert await admin.call("DELETE", "/system/dict-data/delete", id=disabled) == ok(True)
    # cssClass 总是写入（null 也覆盖）
    assert await admin.call("PUT", "/system/dict-data/update", {**data("1", 2), "id": d1}) == ok(True)
    assert (await admin.call("GET", "/system/dict-data/get", id=d1))["data"]["cssClass"] is None
    page = await admin.call("GET", "/system/dict-data/page", dictType=type_name)
    assert [item["id"] for item in page["data"]["list"]] == [d1, d2]  # sort 倒序
    assert await admin.call("GET", "/system/dict-data/page", status=2) == error(
        400, "请求参数不正确:修改状态必须是 [0, 1]"
    )

    assert await admin.call("DELETE", "/system/dict-type/delete", id=type_id) == error(
        1002006005, "无法删除，该字典类型还有字典数据"
    )
    await admin.call(
        "PUT", "/system/dict-type/update", {"id": type_id, "name": "类型" + tag, "type": type_name, "status": 1}
    )
    assert await admin.call("POST", "/system/dict-data/create", data("9", 1)) == error(
        1002006002, "字典类型不处于开启状态，不允许选择"
    )
    assert await admin.call("DELETE", "/system/dict-data/delete-list", ids=f"{d1},{d2}") == ok(True)
    assert await admin.call("DELETE", "/system/dict-type/delete-list", ids="") == SYSTEM_ERROR
    assert await admin.call("DELETE", "/system/dict-type/delete-list", ids=f"{type_id},") == ok(True)
    rows = await env.sql(
        "SELECT deleted + 0, CASE WHEN deleted_time > :old THEN 1 ELSE 0 END FROM system_dict_type WHERE id = :id",
        old=datetime(2000, 1, 1),
        id=type_id,
    )
    assert rows == [(1, 1)]


async def test_infra_config(env: Env) -> None:
    admin = await super_admin(env)
    other = await super_admin(env)
    tag = suffix()
    key = "it.key." + tag

    def body(config_key: str, **extra: Any) -> dict[str, Any]:
        return {"category": "it", "name": "n" + tag, "key": config_key, "value": "v", "visible": True, **extra}

    config_id = await admin.created("/infra/config/create", body(key, remark="r"))
    got = (await admin.call("GET", "/infra/config/get", id=config_id))["data"]
    assert list(got) == ["id", "category", "name", "key", "value", "type", "visible", "remark", "createTime"]
    assert (got["type"], got["visible"], got["key"]) == (2, True, key)
    assert await admin.call("POST", "/infra/config/create", body(key)) == error(1001000002, "参数配置 key 重复")
    # 参数配置全局共享（ConfigDO @TenantIgnore）
    assert await other.call("GET", "/infra/config/get-value-by-key", key=key) == ok("v")
    assert await admin.call("GET", "/infra/config/get-value-by-key", key="missing." + tag) == ok(None)
    assert await admin.call("GET", "/infra/config/get-value-by-key") == error(400, "请求参数缺失:key")
    hidden = await admin.created("/infra/config/create", body(key + ".h", visible=False))
    assert await admin.call("GET", "/infra/config/get-value-by-key", key=key + ".h") == error(
        1001000004, "获取参数配置失败，原因：不允许获取不可见配置"
    )
    explicit = int((await env.sql("SELECT COALESCE(MAX(id), 0) FROM infra_config"))[0][0]) + 1000
    explicit += secrets.randbelow(1000)
    if env.db.kind in (POSTGRESQL, ORACLE):
        # PostgreSQL、Oracle 上 Java 为 IdType.INPUT + @KeySequence：插入前无条件取 infra_config_seq，请求里的 id 不生效
        # （framework.db.insert_returning_id），同一个 id 再建也成功
        previous = await env.next_id("infra_config")
        created = (await admin.call("POST", "/infra/config/create", body(key + ".e", id=explicit)))["data"]
        assert created == previous + 1 != explicit
        explicit = created
        again = (await admin.call("POST", "/infra/config/create", body(key + ".f", id=explicit)))["data"]
        assert again > explicit
        assert await admin.call("DELETE", "/infra/config/delete", id=again) == ok(True)
    elif env.db.kind == SQLSERVER:
        # SQL Server 的自增列不接受显式编号：IdType.AUTO 照样把非 null 的 id 写进 INSERT，由数据库拒绝
        for number in (explicit, 0):
            assert await admin.call("POST", "/infra/config/create", body(key + ".e", id=number)) == SYSTEM_ERROR
        explicit = await admin.created("/infra/config/create", body(key + ".e"))
    else:
        # MySQL 为 IdType.AUTO：正数的 id 照写，重复时主键冲突按系统异常
        assert await admin.call("POST", "/infra/config/create", body(key + ".e", id=explicit)) == ok(explicit)
        assert await admin.call("POST", "/infra/config/create", body(key + ".f", id=explicit)) == SYSTEM_ERROR
    if env.db.kind != SQLSERVER:
        zero = (await admin.call("POST", "/infra/config/create", body(key + ".z", id=0)))["data"]
        assert zero > explicit
        assert await admin.call("DELETE", "/infra/config/delete", id=zero) == ok(True)

    page = await admin.call("GET", "/infra/config/page", key=key, type=2, pageSize=10)
    assert [item["id"] for item in page["data"]["list"]] == [explicit, hidden, config_id]
    assert (await admin.call("GET", "/infra/config/page", type="x"))["msg"] == (
        "请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type "
        "'java.lang.Integer' for property 'type'; For input string: \"x\""
    )
    assert await admin.call("PUT", "/infra/config/update", {**body(key + ".h"), "id": config_id}) == error(
        1001000002, "参数配置 key 重复"
    )
    assert await admin.call("PUT", "/infra/config/update", {**body(key, value="v2"), "id": config_id}) == ok(True)
    assert await admin.call("GET", "/infra/config/get-value-by-key", key=key) == ok("v2")

    builtin = int((await env.sql("SELECT MIN(id) FROM infra_config WHERE type = 1 AND deleted = 0"))[0][0])
    assert await admin.call("DELETE", "/infra/config/delete", id=builtin) == error(
        1001000003, "不能删除类型为系统内置的参数配置"
    )
    assert await admin.call("DELETE", "/infra/config/delete-list", ids=f"{hidden},{builtin}") == error(
        1001000003, "不能删除类型为系统内置的参数配置"
    )
    assert await admin.call("DELETE", "/infra/config/delete-list", ids="") == SYSTEM_ERROR
    assert await admin.call("DELETE", "/infra/config/delete", id=999999999) == error(1001000001, "参数配置不存在")
    assert await admin.call("DELETE", "/infra/config/delete-list", ids=f"{hidden},{explicit},") == ok(True)
    assert await admin.call("DELETE", "/infra/config/delete", id=config_id) == ok(True)
    rows = await env.sql("SELECT updater FROM infra_config WHERE id IN (:a, :b) ORDER BY id", a=config_id, b=hidden)
    assert rows == [(str(admin.user_id),), (str(admin.user_id),)]
