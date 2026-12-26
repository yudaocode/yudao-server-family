"""System 角色、菜单与授权的真库集成：真实 MySQL 或 PostgreSQL 与 Redis，经 ASGI 进程内调用路由。

覆盖：角色与菜单的 CRUD 与业务错误码、角色操作日志（提交后写入、差异文案）与操作日志查询、租户套餐对菜单列表和
角色菜单分配的过滤、用户角色分配、JSON 集合的 null 成员、权限码与参数校验的先后、两租户隔离、逻辑删除补 updater。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from .conftest import Env
from .test_system_admin import FORBIDDEN, SYSTEM_ERROR, error, granted_user, ok, suffix, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


def role_body(name: str, code: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, "code": code, "sort": 1, "status": 0, **extra}


async def operate_logs(env: Env, tenant_id: int, biz_id: int) -> list[tuple[Any, ...]]:
    rows = await env.sql(
        "SELECT sub_type, action, user_id, request_method, request_url FROM system_operate_log "
        "WHERE tenant_id = :t AND type = 'SYSTEM 角色' AND biz_id = :b ORDER BY id",
        t=tenant_id,
        b=biz_id,
    )
    return [tuple(row) for row in rows]


async def live_ids(env: Env, table: str, column: str, key: str, value: int) -> list[int]:
    rows = await env.sql(f"SELECT {column} FROM {table} WHERE {key} = :v AND deleted = 0 ORDER BY {column}", v=value)
    return [int(row[0]) for row in rows]


async def create_menu(env: Env, name: str, menu_type: int = 3, parent_id: int = 0, status: int = 0) -> int:
    return await env.insert(
        "INSERT INTO system_menu (name, permission, type, sort, parent_id, path, icon, component, status) "
        "VALUES (:n, '', :t, 0, :p, '', '', '', :s)",
        n=name,
        t=menu_type,
        p=parent_id,
        s=status,
    )


async def package_tenant(env: Env, menu_ids: list[int]) -> int:
    package_id = await env.insert(
        "INSERT INTO system_tenant_package (name, status, remark, menu_ids) VALUES (:n, 0, '', :m)",
        n="it-pkg-" + suffix(),
        m="[" + ",".join(str(item) for item in menu_ids) + "]",
    )
    return await env.insert(
        "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count)"
        " VALUES (:n, 'it', 0, '', :p, :e, 100)",
        n="it-" + suffix(),
        p=package_id,
        e=datetime(2099, 1, 1),
    )


async def test_role_crud_operate_logs_and_data_scope(env: Env) -> None:
    admin = await super_admin(env)
    tag = suffix()
    name, code = "角色" + tag, "it_role_" + tag
    role_id = await admin.created("/system/role/create", role_body(name, code, remark="备注"))
    assert await admin.call("POST", "/system/role/create", role_body(name, "x" + code)) == error(
        1002002001, f"已经存在名为【{name}】的角色"
    )
    assert await admin.call("POST", "/system/role/create", role_body("x" + name, code)) == error(
        1002002002, f"已经存在标识为【{code}】的角色"
    )
    assert await admin.call("POST", "/system/role/create", role_body("y" + name, "super_admin")) == error(
        1002002005, "标识【super_admin】不能使用"
    )
    got = (await admin.call("GET", "/system/role/get", id=role_id))["data"]
    assert list(got) == [
        "id",
        "name",
        "code",
        "sort",
        "status",
        "type",
        "remark",
        "dataScope",
        "dataScopeDeptIds",
        "createTime",
    ]
    assert (got["type"], got["dataScope"], got["dataScopeDeptIds"], got["remark"]) == (2, 1, None, "备注")

    renamed = name + "改"
    update = {**role_body(renamed, code, sort=2), "id": role_id}
    assert await admin.call("PUT", "/system/role/update", update) == ok(True)
    # 系统内置角色（type=1）不能修改
    # 内置角色用另一个后缀：名字唯一（不与其它用例的内置角色重名），也不被下面按 tag 筛选的分页带出
    builtin_name = "内置" + suffix()
    builtin = await env.create_role(admin.tenant_id, "it_builtin_" + tag, name=builtin_name)
    assert await admin.call("PUT", "/system/role/update", {**role_body("b" + tag, "b" + tag), "id": builtin}) == error(
        1002002003, "不能操作类型为系统内置的角色"
    )
    assert await admin.call("PUT", "/system/role/update", role_body("n" + tag, "n" + tag)) == error(
        1002002000, "角色不存在"
    )

    # 数据范围：部门编号按 HashSet 顺序去重写入；显式 null 不改该列
    scope = {"roleId": role_id, "dataScope": 2, "dataScopeDeptIds": [17, 1, 16, 17]}
    assert await admin.call("POST", "/system/permission/assign-role-data-scope", scope) == ok(True)
    assert await env.sql("SELECT data_scope, data_scope_dept_ids FROM system_role WHERE id = :id", id=role_id) == [
        (2, "[16,17,1]")
    ]
    assert (await admin.call("GET", "/system/role/get", id=role_id))["data"]["dataScopeDeptIds"] == [16, 17, 1]
    scope = {"roleId": role_id, "dataScope": 3, "dataScopeDeptIds": None}
    assert await admin.call("POST", "/system/permission/assign-role-data-scope", scope) == ok(True)
    assert await env.sql("SELECT data_scope, data_scope_dept_ids FROM system_role WHERE id = :id", id=role_id) == [
        (3, "[16,17,1]")
    ]
    assert await admin.call(
        "POST", "/system/permission/assign-role-data-scope", {"roleId": role_id, "dataScope": 2}
    ) == ok(True)
    assert await env.sql("SELECT data_scope_dept_ids FROM system_role WHERE id = :id", id=role_id) == [("[]",)]

    # 分页按 sort 升序；精简列表只含开启的角色
    other_id = await admin.created("/system/role/create", role_body("另" + tag, "it_other_" + tag, status=1))
    page = await admin.call("GET", "/system/role/page", name=tag, pageSize=10)
    assert [item["id"] for item in page["data"]["list"]] == [other_id, role_id]
    simple = [item["id"] for item in (await admin.call("GET", "/system/role/simple-list"))["data"]]
    assert role_id in simple and other_id not in simple

    # 删除角色同时删除用户、菜单授权，补 updater
    user_id = await env.create_user(admin.tenant_id, "it" + tag, "Pw" + tag)
    await env.grant_role(user_id, role_id, admin.tenant_id)
    menu_id = await create_menu(env, "it 删除 " + tag)
    await env.insert(
        "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES (:r, :m, :t)",
        r=role_id,
        m=menu_id,
        t=admin.tenant_id,
    )
    assert await admin.call("DELETE", "/system/role/delete", id=role_id) == ok(True)
    assert await env.sql("SELECT deleted + 0, updater FROM system_role WHERE id = :id", id=role_id) == [
        (1, str(admin.user_id))
    ]
    assert await live_ids(env, "system_user_role", "user_id", "role_id", role_id) == []
    assert await live_ids(env, "system_role_menu", "menu_id", "role_id", role_id) == []
    assert await admin.call("DELETE", "/system/role/delete", id=role_id) == error(1002002000, "角色不存在")

    # 操作日志：创建、更新（差异按属性名排序，角色名取修改前的值）、删除
    user = admin.user_id
    url = "/admin-api/system/role/"
    assert await operate_logs(env, admin.tenant_id, role_id) == [
        ("创建角色", f"创建了角色【{name}】", user, "POST", url + "create"),
        (
            "更新角色",
            f"更新了角色【{name}】: 【角色名称】从【{name}】修改为【{renamed}】；"
            "删除了【备注】：【备注】；【显示顺序】从【1】修改为【2】",
            user,
            "PUT",
            url + "update",
        ),
        ("删除角色", f"删除了角色【{renamed}】", user, "DELETE", url + "delete"),
    ]
    page = await admin.call("GET", "/system/operate-log/page", bizId=role_id, type="角色")
    assert [item["subType"] for item in page["data"]["list"]] == ["删除角色", "更新角色", "创建角色"]
    first = page["data"]["list"][0]
    assert first["userName"] is not None and first["userId"] == admin.user_id
    detail = await admin.call("GET", "/system/operate-log/get", id=first["id"])
    assert detail["data"]["userName"] is None and detail["data"]["bizId"] == role_id
    # 失败（回滚）的修改不写日志：与本用例的内置角色同名（库里只有这一行同名；多行同名按系统异常见
    # test_select_one_rows.py）
    duplicate = {**role_body(builtin_name, "it_other_" + tag), "id": other_id}
    assert await admin.call("PUT", "/system/role/update", duplicate) == error(
        1002002001, f"已经存在名为【{builtin_name}】的角色"
    )
    assert len(await operate_logs(env, admin.tenant_id, other_id)) == 1

    # 批量删除：按顺序校验到 null 报不存在，整体不删；空集合成功
    assert await admin.call("DELETE", "/system/role/delete-list", ids=f"{other_id},,") == error(
        1002002000, "角色不存在"
    )
    assert await live_ids(env, "system_role", "id", "id", other_id) == [other_id]
    assert await admin.call("DELETE", "/system/role/delete-list", ids=f"{other_id},{builtin}") == error(
        1002002003, "不能操作类型为系统内置的角色"
    )
    assert await admin.call("DELETE", "/system/role/delete-list", ids="") == ok(True)
    assert await admin.call("DELETE", "/system/role/delete-list", ids=str(other_id)) == ok(True)
    assert await live_ids(env, "system_role", "id", "id", other_id) == []


async def test_role_page_without_validation(env: Env) -> None:
    admin = await super_admin(env)
    roles = int(
        (await env.sql("SELECT COUNT(*) FROM system_role WHERE tenant_id = :t AND deleted = 0", t=admin.tenant_id))[0][
            0
        ]
    )
    page = (await admin.call("GET", "/system/role/page", pageSize="-5"))["data"]
    assert (page["total"], len(page["list"])) == (0, roles)
    page = (await admin.call("GET", "/system/role/page", pageNo="", pageSize="-1"))["data"]
    assert (page["total"], len(page["list"])) == (roles, roles)
    assert await admin.call("GET", "/system/role/page", pageNo="") == SYSTEM_ERROR
    assert await admin.call("GET", "/system/role/page", pageSize=" ") == SYSTEM_ERROR


async def test_menu_crud_and_validation(env: Env) -> None:
    admin = await super_admin(env)
    tag = suffix()

    def menu_body(name: str, menu_type: int = 1, parent_id: int = 0, **extra: Any) -> dict[str, Any]:
        return {"name": name, "type": menu_type, "sort": 1, "parentId": parent_id, "status": 0, **extra}

    directory = await admin.created("/system/menu/create", menu_body("目录" + tag, path="/it-" + tag))
    page_menu = await admin.created(
        "/system/menu/create", menu_body("菜单" + tag, 2, directory, componentName="It" + tag, path="p")
    )
    button = await admin.created(
        "/system/menu/create",
        menu_body("按钮" + tag, 3, page_menu, permission="it:" + tag, path="ignored", componentName="Btn" + tag),
    )
    got = (await admin.call("GET", "/system/menu/get", id=button))["data"]
    assert list(got) == [
        "id",
        "name",
        "permission",
        "type",
        "sort",
        "parentId",
        "path",
        "icon",
        "component",
        "componentName",
        "status",
        "visible",
        "keepAlive",
        "alwaysShow",
        "createTime",
    ]
    # 按钮的组件、组件名、图标、路由地址置空串；可选布尔取列默认值
    assert (got["path"], got["componentName"], got["icon"], got["component"]) == (env.empty,) * 4
    assert (got["visible"], got["keepAlive"], got["alwaysShow"]) == (True, True, True)

    assert await admin.call("POST", "/system/menu/create", menu_body("目录" + tag)) == error(
        1002001000, "已经存在该名字的菜单"
    )
    assert await admin.call("POST", "/system/menu/create", menu_body("x" + tag, 2, 999999999)) == error(
        1002001001, "父菜单不存在"
    )
    assert await admin.call("POST", "/system/menu/create", menu_body("y" + tag, 3, button)) == error(
        1002001005, "父菜单的类型必须是目录或者菜单"
    )
    assert await admin.call("POST", "/system/menu/create", menu_body("z" + tag, 2, componentName="It" + tag)) == error(
        1002001006, "已经存在该组件名的菜单"
    )
    # 组件名为 Hutool 空白（不换行空格）时不判重
    blank = chr(0xA0)
    first_blank = await admin.created("/system/menu/create", menu_body("b1" + tag, 2, componentName=blank))
    second_blank = await admin.created("/system/menu/create", menu_body("b2" + tag, 2, componentName=blank))
    assert await admin.call(
        "PUT", "/system/menu/update", {**menu_body("b" + tag), "id": directory, "parentId": directory}
    ) == error(1002001002, "不能设置自己为父菜单")
    assert await admin.call("PUT", "/system/menu/update", menu_body("n" + tag)) == error(1002001003, "菜单不存在")
    assert await admin.call(
        "PUT", "/system/menu/update", {**menu_body("目录改" + tag, visible=False), "id": directory}
    ) == ok(True)
    got = (await admin.call("GET", "/system/menu/get", id=directory))["data"]
    assert (got["name"], got["visible"], got["path"]) == ("目录改" + tag, False, "/it-" + tag)

    listed = await admin.call("GET", "/system/menu/list", name=tag)
    assert {item["id"] for item in listed["data"]} == {directory, page_menu, button, first_blank, second_blank}
    # 精简列表剔除禁用菜单及其子孙
    await admin.call("PUT", "/system/menu/update", {**menu_body("菜单" + tag, 2, directory, status=1), "id": page_menu})
    simple = {item["id"] for item in (await admin.call("GET", "/system/menu/simple-list"))["data"]}
    assert directory in simple and page_menu not in simple and button not in simple

    assert await admin.call("DELETE", "/system/menu/delete", id=page_menu) == error(1002001004, "存在子菜单，无法删除")
    assert await admin.call("DELETE", "/system/menu/delete", id=999999999) == error(1002001003, "菜单不存在")
    # 批量删除含 null：Java 清理缓存时键为 null，整体回滚
    assert await admin.call("DELETE", "/system/menu/delete-list", ids=f"{first_blank},") == SYSTEM_ERROR
    assert await live_ids(env, "system_menu", "id", "id", first_blank) == [first_blank]
    assert await admin.call("DELETE", "/system/menu/delete-list", ids=f"{first_blank},{second_blank}") == ok(True)
    assert await admin.call("DELETE", "/system/menu/delete-list", ids="") == ok(True)
    assert await admin.call("DELETE", "/system/menu/delete", id=button) == ok(True)
    assert await env.sql("SELECT deleted + 0, updater FROM system_menu WHERE id = :id", id=button) == [
        (1, str(admin.user_id))
    ]


async def test_tenant_package_filters_menus_and_role_menu_assignment(env: Env) -> None:
    tag = suffix()
    in_package = await create_menu(env, "套餐内 " + tag)
    outside = await create_menu(env, "套餐外 " + tag)
    tenant_id = await package_tenant(env, [in_package])
    tenant_admin = await super_admin(env, tenant_id)
    # 租户里的超级管理员看全部菜单；普通用户只看套餐里的菜单
    listed = {item["id"] for item in (await tenant_admin.call("GET", "/system/menu/list", name=tag))["data"]}
    assert listed == {in_package, outside}
    viewer = await granted_user(env, tenant_id, ("system:menu:query", "system:permission:assign-role-menu"))
    listed = {item["id"] for item in (await viewer.call("GET", "/system/menu/list", name=tag))["data"]}
    assert listed == {in_package}

    role_id = await env.create_role(tenant_id, "it_assign_" + tag)
    body = {"roleId": role_id, "menuIds": [None, in_package, outside, in_package]}
    assert await viewer.call("POST", "/system/permission/assign-role-menu", body) == ok(True)
    assert await live_ids(env, "system_role_menu", "menu_id", "role_id", role_id) == [in_package]
    assert await viewer.call("GET", "/system/permission/list-role-menus", roleId=role_id) == ok([in_package])
    assert await viewer.call("POST", "/system/permission/assign-role-menu", {"roleId": role_id, "menuIds": None}) == (
        SYSTEM_ERROR
    )
    assert await viewer.call("POST", "/system/permission/assign-role-menu", {"roleId": role_id}) == ok(True)
    assert await live_ids(env, "system_role_menu", "menu_id", "role_id", role_id) == []
    assert await viewer.call("POST", "/system/permission/assign-role-menu", {"menuIds": []}) == error(
        400, "请求参数不正确:角色编号不能为空"
    )
    assert await viewer.call(
        "POST", "/system/permission/assign-role-menu", {"roleId": role_id, "menuIds": [1, "x"]}
    ) == (error(400, "请求参数类型错误:x"))

    # 系统租户：过滤掉不存在的菜单；超级管理员角色的菜单为全部菜单
    admin = await super_admin(env)
    role_id = await env.create_role(admin.tenant_id, "it_sys_" + tag)
    body = {"roleId": role_id, "menuIds": [outside, 999999999]}
    assert await admin.call("POST", "/system/permission/assign-role-menu", body) == ok(True)
    assert await live_ids(env, "system_role_menu", "menu_id", "role_id", role_id) == [outside]
    (super_role,) = (
        await env.sql("SELECT role_id FROM system_user_role WHERE user_id = :u AND deleted = 0", u=admin.user_id)
    )[0]
    all_menus = (await admin.call("GET", "/system/permission/list-role-menus", roleId=super_role))["data"]
    assert {in_package, outside} <= set(all_menus)
    # 删除菜单只清理当前租户的角色菜单授权
    other_role = await env.create_role(tenant_id, "it_keep_" + tag)
    await env.insert(
        "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES (:r, :m, :t)",
        r=other_role,
        m=outside,
        t=tenant_id,
    )
    assert await admin.call("DELETE", "/system/menu/delete", id=outside) == ok(True)
    assert await live_ids(env, "system_role_menu", "menu_id", "role_id", role_id) == []
    assert await live_ids(env, "system_role_menu", "menu_id", "role_id", other_role) == [outside]


async def test_assign_user_role_and_null_members(env: Env) -> None:
    admin = await super_admin(env)
    tag = suffix()
    user_id = await env.create_user(admin.tenant_id, "it" + tag, "Pw" + tag)
    first = await admin.created("/system/role/create", role_body("甲" + tag, "a" + tag))
    second = await admin.created("/system/role/create", role_body("乙" + tag, "b" + tag))
    body = {"userId": user_id, "roleIds": [second, first]}
    assert await admin.call("POST", "/system/permission/assign-user-role", body) == ok(True)
    assert sorted((await admin.call("GET", "/system/permission/list-user-roles", userId=user_id))["data"]) == sorted(
        [first, second]
    )
    # null 成员：Java 插入 role_id 为 NULL 失败、整体回滚
    body = {"userId": user_id, "roleIds": [first, None]}
    assert await admin.call("POST", "/system/permission/assign-user-role", body) == SYSTEM_ERROR
    assert await live_ids(env, "system_user_role", "role_id", "user_id", user_id) == sorted([first, second])
    assert await admin.call(
        "POST", "/system/permission/assign-user-role", {"userId": user_id, "roleIds": [first]}
    ) == ok(True)
    assert await live_ids(env, "system_user_role", "role_id", "user_id", user_id) == [first]
    assert await admin.call("POST", "/system/permission/assign-user-role", {"userId": user_id, "roleIds": None}) == ok(
        True
    )
    assert await live_ids(env, "system_user_role", "role_id", "user_id", user_id) == []
    assert await admin.call("GET", "/system/permission/list-user-roles") == error(400, "请求参数缺失:userId")

    # 数据权限部门含 null：Java 的 Set<Long> 保留 null 成员，绑定不报错，照常先做权限判定（公共 E2E
    # RoleMenuWireTest.test_null_members：有权限时原样存成 [null]）
    plain = await granted_user(env, admin.tenant_id, ())
    body = {"roleId": first, "dataScope": 2, "dataScopeDeptIds": [None]}
    assert await plain.call("POST", "/system/permission/assign-role-data-scope", body) == FORBIDDEN
    assert await plain.call("POST", "/system/permission/assign-role-data-scope", {**body, "dataScopeDeptIds": []}) == (
        FORBIDDEN
    )
    assert await admin.call("POST", "/system/permission/assign-role-data-scope", {"roleId": first, "dataScope": 9}) == (
        error(400, "请求参数不正确:数据范围必须是 [1, 2, 3, 4, 5]")
    )


async def test_permission_codes_and_tenant_isolation(env: Env) -> None:
    admin = await super_admin(env)
    other = await super_admin(env)
    plain = await granted_user(env, admin.tenant_id, ())
    for method, path in (
        ("GET", "/system/role/page"),
        ("GET", "/system/menu/list"),
        ("GET", "/system/operate-log/page"),
    ):
        assert await plain.call(method, path) == FORBIDDEN
    assert await plain.call("GET", "/system/permission/list-role-menus", roleId=1) == FORBIDDEN
    # 参数校验先于权限
    assert await plain.call("POST", "/system/role/create", role_body("n", "c", status=5)) == error(
        400, "请求参数不正确:状态必须是 [0, 1]"
    )
    assert await plain.call("POST", "/system/role/create", role_body("n", "c")) == FORBIDDEN
    assert await plain.call("POST", "/system/menu/create", {"name": "m", "sort": 1, "parentId": 0, "status": 0}) == (
        error(400, "请求参数不正确:菜单类型不能为空")
    )
    assert await plain.call("GET", "/system/menu/get", id="x") == error(
        400,
        "请求参数类型错误:Method parameter 'id': Failed to convert value of type 'java.lang.String' to required type "
        "'java.lang.Long'; For input string: \"x\"",
    )
    assert await plain.call("GET", "/system/menu/get", id=1) == FORBIDDEN
    for path in ("/system/role/simple-list", "/system/menu/simple-list"):
        assert (await plain.call("GET", path))["code"] == 0

    tag = suffix()
    role_id = await admin.created("/system/role/create", role_body("隔离" + tag, "iso" + tag))
    assert await other.call("GET", "/system/role/get", id=role_id) == ok(None)
    assert await other.call("PUT", "/system/role/update", {**role_body("改", "c" + tag), "id": role_id}) == error(
        1002002000, "角色不存在"
    )
    assert await other.call("DELETE", "/system/role/delete", id=role_id) == error(1002002000, "角色不存在")
    assert role_id not in [item["id"] for item in (await other.call("GET", "/system/role/simple-list"))["data"]]
    # 角色名、标识只在租户内判重
    await other.created("/system/role/create", role_body("隔离" + tag, "iso" + tag))
    # 操作日志按租户隔离
    (log_id,) = (await env.sql("SELECT id FROM system_operate_log WHERE biz_id = :b", b=role_id))[0]
    assert await other.call("GET", "/system/operate-log/get", id=log_id) == ok(None)
    assert (await other.call("GET", "/system/operate-log/page", bizId=role_id))["data"] == {"list": [], "total": 0}
