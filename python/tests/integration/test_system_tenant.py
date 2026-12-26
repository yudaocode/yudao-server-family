"""System 租户、租户套餐管理的真库集成：真实 MySQL 或 PostgreSQL 与 Redis，经 ASGI 进程内调用路由。

覆盖：套餐 CRUD 与校验（名称唯一、状态、menuIds 必填与 null 成员）、创建租户在一个事务里建租户管理员角色与账号（失败
整体回滚、不写日志）、新租户管理员登录后的权限、租户名与域名唯一、过期时间按毫秒时间戳、租户换套餐与套餐改菜单
时的角色菜单传播（管理员换成套餐菜单，其它角色取交集）、系统租户不能修改删除、批量删除的 null 成员、权限码（参数
错误先于权限）、逻辑删除补 updater/update_time。
"""

from __future__ import annotations

from typing import Any

import pytest

from app.framework.common.util.collection import hash_set_order

from .conftest import Env
from .test_auth_flow import INFO, bearer, login
from .test_system_admin import FORBIDDEN, SYSTEM_ERROR, Admin, error, granted_user, ok, suffix, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

# 2099-01-01 00:00:00（Asia/Shanghai）的毫秒时间戳
EXPIRE_MILLIS = 4070880000000


async def create_menu(env: Env, permission: str) -> int:
    return await env.insert(
        "INSERT INTO system_menu (name, permission, type, sort, parent_id, path, icon, component, component_name, "
        "status, visible, keep_alive, always_show) VALUES (:name, :permission, 3, 0, 0, '', '#', NULL, NULL, 0, "
        f"{env.flag(True)}, {env.flag(True)}, {env.flag(True)})",
        name="it 菜单 " + permission,
        permission=permission,
    )


async def role_menus(env: Env, role_id: int) -> list[int]:
    rows = await env.sql("SELECT menu_id FROM system_role_menu WHERE role_id = :r AND deleted = 0", r=role_id)
    return sorted(int(row[0]) for row in rows)


def tenant_body(name: str, package_id: int, **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "contactName": "联系人",
        "status": 0,
        "websites": [],
        "packageId": package_id,
        "expireTime": EXPIRE_MILLIS,
        "accountCount": 5,
        "username": "adm" + suffix(),
        "password": "pass1234",
        **extra,
    }


async def test_app_tenant_by_website(env: Env) -> None:
    """AppTenantController：登录前按域名找租户，不需要 tenant-id，仅返回 id 和 name。"""
    name = "it-app-" + suffix()
    website = name + ".example.org:443"
    tenant_id = await env.create_tenant(name=name, website=website)
    path = "/app-api/system/tenant/get-by-website"
    assert (await env.client.get(path, params={"website": website})).json() == ok({"id": tenant_id, "name": name})
    assert (await env.client.get(path, params={"website": "a.example.org:１２"})).json() == error(
        400, "请求参数不正确:网站域名格式不正确"
    )
    assert (await env.client.get(path)).json()["code"] == 400
    await env.sql("UPDATE system_tenant SET status = 1 WHERE id = :id", id=tenant_id)
    assert (await env.client.get(path, params={"website": website})).json() == ok(None)


async def test_package_crud_and_validation(env: Env) -> None:
    admin = await super_admin(env)
    tag = suffix()
    menus = [await create_menu(env, f"it:{tag}:{index}") for index in range(3)]
    name = "it 套餐 " + tag
    package_id = await admin.created(
        "/system/tenant-package/create", {"name": name, "status": 0, "menuIds": [menus[2], menus[0], menus[1]]}
    )
    got = await admin.call("GET", "/system/tenant-package/get", id=package_id)
    assert got["data"]["menuIds"] == hash_set_order(menus)
    # remark 为 null 时 MyBatis-Plus 插入不带该列，取列默认值 ''
    assert (got["data"]["name"], got["data"]["status"], got["data"]["remark"]) == (name, 0, env.empty)
    assert await admin.call("POST", "/system/tenant-package/create", {"name": name, "status": 0, "menuIds": []}) == (
        error(1_002_016_003, "已经存在该名字的租户套餐")
    )
    # 校验：名称、状态、菜单必填；null 成员同 Java 的 Set<Long> 保留，原样存成 JSON [null]
    # （公共 E2E test_package_null_menu）
    for body, message in (
        ({"name": "", "status": 0, "menuIds": []}, "套餐名不能为空"),
        ({"name": "x" + tag, "status": 2, "menuIds": []}, "状态必须是 [0, 1]"),
        ({"name": "x" + tag, "status": 0}, "关联的菜单编号不能为空"),
    ):
        assert await admin.call("POST", "/system/tenant-package/create", body) == error(
            400, "请求参数不正确:" + message
        )
    null_name = "空成员 " + tag
    null_package = await admin.created(
        "/system/tenant-package/create", {"name": null_name, "status": 0, "menuIds": [None]}
    )
    assert await env.sql("SELECT menu_ids FROM system_tenant_package WHERE id = :i", i=null_package) == [("[null]",)]
    got = await admin.call("GET", "/system/tenant-package/get", id=null_package)
    assert got["data"]["menuIds"] == [None], got
    assert await admin.call("DELETE", "/system/tenant-package/delete", id=null_package) == ok(True)

    page = await admin.call("GET", "/system/tenant-package/page", pageNo=1, pageSize=10, name=tag)
    assert [item["id"] for item in page["data"]["list"]] == [package_id]
    simple = await admin.call("GET", "/system/tenant-package/simple-list")
    assert {"id": package_id, "name": name} in simple["data"]
    renamed = name + "改"
    assert await admin.call(
        "PUT", "/system/tenant-package/update", {"id": package_id, "name": renamed, "status": 1, "menuIds": [menus[0]]}
    ) == ok(True)
    simple = await admin.call("GET", "/system/tenant-package/get-simple-list")
    assert package_id not in [item["id"] for item in simple["data"]]
    assert await admin.call(
        "PUT", "/system/tenant-package/update", {"id": -1, "name": "n" + tag, "status": 0, "menuIds": []}
    ) == error(1_002_016_000, "租户套餐不存在")
    # 删除补 updater、update_time
    assert await admin.call("DELETE", "/system/tenant-package/delete", id=package_id) == ok(True)
    rows = await env.sql("SELECT deleted + 0, updater FROM system_tenant_package WHERE id = :id", id=package_id)
    assert [(int(row[0]), row[1]) for row in rows] == [(1, str(admin.user_id))]
    assert await admin.call("DELETE", "/system/tenant-package/delete", id=package_id) == error(
        1_002_016_000, "租户套餐不存在"
    )
    # 批量删除不校验存在，null 成员匹配不到行
    assert await admin.call("DELETE", "/system/tenant-package/delete-list", ids=f"{package_id},,-1") == ok(True)


async def test_create_tenant_rolls_back_and_provisions_admin(env: Env) -> None:
    admin = await super_admin(env)
    tag = suffix()
    menu_1, menu_2 = await create_menu(env, f"it:{tag}:one"), await create_menu(env, f"it:{tag}:two")
    package_id = await admin.created(
        "/system/tenant-package/create", {"name": "it 租户套餐 " + tag, "status": 0, "menuIds": [menu_1, menu_2]}
    )
    name = "it-tenant-" + tag
    body = tenant_body(name, package_id, accountCount=0, websites=[f"{tag}.example.com"], contactMobile="15601691300")
    (last_role,) = (await env.sql("SELECT COALESCE(MAX(id), 0) FROM system_role"))[0]
    (last_log,) = (await env.sql("SELECT COALESCE(MAX(id), 0) FROM system_operate_log"))[0]
    # 配额为 0：创建管理员失败，租户、角色、用户整体回滚，也不写日志
    assert await admin.call("POST", "/system/tenant/create", body) == error(
        1_002_003_008, "创建用户失败，原因：超过租户最大租户配额(0)！"
    )
    assert await env.sql("SELECT id FROM system_tenant WHERE name = :n", n=name) == []
    assert await env.sql("SELECT id FROM system_users WHERE username = :u", u=body["username"]) == []
    assert await env.sql("SELECT id FROM system_role WHERE id > :id", id=last_role) == []
    assert await env.sql("SELECT id FROM system_operate_log WHERE id > :id", id=last_log) == []

    tenant_id = await admin.created("/system/tenant/create", {**body, "accountCount": 5})
    assert await admin.call("POST", "/system/tenant/create", {**body, "accountCount": 5}) == error(
        1_002_015_004, f"名字为【{name}】的租户已存在"
    )
    assert await admin.call(
        "POST", "/system/tenant/create", tenant_body("other" + tag, package_id, websites=[f"{tag}.example.com"])
    ) == error(1_002_015_005, f"域名为【{tag}.example.com】的租户已存在")
    got = (await admin.call("GET", "/system/tenant/get", id=tenant_id))["data"]
    assert got["websites"] == [f"{tag}.example.com"]
    assert (got["expireTime"], got["packageId"], got["contactMobile"]) == (EXPIRE_MILLIS, package_id, "15601691300")
    (user_id, contact_user_id) = (
        await env.sql(
            "SELECT u.id, t.contact_user_id FROM system_users u JOIN system_tenant t ON t.id = u.tenant_id "
            "WHERE u.username = :u AND u.tenant_id = :t",
            u=body["username"],
            t=tenant_id,
        )
    )[0]
    assert user_id == contact_user_id
    roles = await env.sql(
        "SELECT id, name, type, remark FROM system_role WHERE tenant_id = :t AND code = 'tenant_admin'", t=tenant_id
    )
    assert [tuple(row[1:]) for row in roles] == [("租户管理员", 1, "系统自动生成")]
    admin_role = int(roles[0][0])
    assert await role_menus(env, admin_role) == sorted([menu_1, menu_2])
    logs = await env.sql(
        "SELECT type, sub_type, biz_id, tenant_id, creator, updater FROM system_operate_log WHERE id > :id ORDER BY id",
        id=last_log,
    )
    # 操作人是发起创建的管理员，不是新租户的管理员
    operator = str(admin.user_id)
    assert [tuple(row) for row in logs] == [
        ("SYSTEM 角色", "创建角色", admin_role, tenant_id, operator, operator),
        ("SYSTEM 用户", "创建用户", user_id, tenant_id, operator, operator),
    ]
    # 新租户管理员可以登录，权限为套餐菜单
    login_body = await login(env, tenant_id, body["username"], "pass1234")
    assert login_body["code"] == 0, login_body
    info = await env.client.get(INFO, headers=bearer(login_body["data"]["accessToken"], tenant_id))
    assert sorted(info.json()["data"]["permissions"]) == sorted([f"it:{tag}:one", f"it:{tag}:two"])


async def test_package_switch_and_menu_propagation(env: Env) -> None:
    admin = await super_admin(env)
    tag = suffix()
    menus = [await create_menu(env, f"it:{tag}:m{index}") for index in range(3)]
    menu_1, menu_2, menu_3 = menus
    old_package = await admin.created(
        "/system/tenant-package/create", {"name": "it 原套餐 " + tag, "status": 0, "menuIds": [menu_1, menu_2]}
    )
    new_package = await admin.created(
        "/system/tenant-package/create", {"name": "it 新套餐 " + tag, "status": 0, "menuIds": [menu_3]}
    )
    name = "it-switch-" + tag
    tenant_id = await admin.created("/system/tenant/create", tenant_body(name, old_package))
    (admin_role,) = (
        await env.sql("SELECT id FROM system_role WHERE tenant_id = :t AND code = 'tenant_admin'", t=tenant_id)
    )[0]
    ordinary = await env.create_role(tenant_id, "it_ord_" + tag)
    for menu in (menu_1, menu_2):
        await env.insert(
            "INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES (:r, :m, :t)",
            r=ordinary,
            m=menu,
            t=tenant_id,
        )
    # 套餐改菜单：管理员换成套餐菜单，其它角色取交集
    assert await admin.call(
        "PUT",
        "/system/tenant-package/update",
        {"id": old_package, "name": "it 原套餐 " + tag, "status": 0, "menuIds": [menu_1, menu_3]},
    ) == ok(True)
    assert await role_menus(env, admin_role) == sorted([menu_1, menu_3])
    assert await role_menus(env, ordinary) == [menu_1]
    assert await admin.call("DELETE", "/system/tenant-package/delete", id=old_package) == error(
        1_002_016_001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除"
    )
    assert await admin.call("DELETE", "/system/tenant-package/delete-list", ids=str(old_package)) == error(
        1_002_016_001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除"
    )
    # 租户换套餐：同样传播；禁用的套餐不能换入
    update = {
        key: value for key, value in tenant_body(name, new_package).items() if key not in ("username", "password")
    }
    assert await admin.call("PUT", "/system/tenant/update", {**update, "id": tenant_id}) == ok(True)
    assert await role_menus(env, admin_role) == [menu_3]
    assert await role_menus(env, ordinary) == []
    assert await admin.call(
        "PUT",
        "/system/tenant-package/update",
        {"id": old_package, "name": "it 原套餐 " + tag, "status": 1, "menuIds": [menu_1]},
    ) == ok(True)
    assert await admin.call("PUT", "/system/tenant/update", {**update, "id": tenant_id, "packageId": old_package}) == (
        error(1_002_016_002, f"名字为【it 原套餐 {tag}】的租户套餐已被禁用")
    )
    # 系统租户（套餐编号 0）不能修改、删除；不存在的租户
    assert await admin.call("PUT", "/system/tenant/update", {**update, "id": admin.tenant_id}) == error(
        1_002_015_003, "系统租户不能进行修改、删除等操作！"
    )
    assert await admin.call("DELETE", "/system/tenant/delete", id=admin.tenant_id) == error(
        1_002_015_003, "系统租户不能进行修改、删除等操作！"
    )
    assert await admin.call("DELETE", "/system/tenant/delete-list", ids=f"{tenant_id},,") == error(
        1_002_015_000, "租户不存在"
    )
    assert await admin.call("DELETE", "/system/tenant/delete-list", ids="") == ok(True)
    page = await admin.call("GET", "/system/tenant/page", pageNo=1, pageSize=10, name=name)
    assert [item["id"] for item in page["data"]["list"]] == [tenant_id]
    assert await admin.call("DELETE", "/system/tenant/delete", id=tenant_id) == ok(True)
    rows = await env.sql("SELECT deleted + 0, updater FROM system_tenant WHERE id = :id", id=tenant_id)
    assert [(int(row[0]), row[1]) for row in rows] == [(1, str(admin.user_id))]
    assert await admin.call("GET", "/system/tenant/get", id=tenant_id) == ok(None)


async def test_historical_package_null_and_empty_menus(env: Env) -> None:
    """历史套餐（Java 写入）的 menu_ids 含 null 成员、为空数组或空白文本：读接口按 Java 原样返回；用含 null 的
    套餐创建租户、租户换入该套餐时，租户管理员角色的授权写入 menu_id 为 NULL 失败，按系统异常整体回滚。"""
    admin = await super_admin(env)
    tag = suffix()
    menu_1, menu_2 = await create_menu(env, f"it:{tag}:h1"), await create_menu(env, f"it:{tag}:h2")
    packages: dict[str, int] = {}
    # menu_ids 列 NOT NULL；空白文本与 NULL 一样读成 null（MyBatis-Plus AbstractJsonTypeHandler 先判 isBlank）
    for key, column in (("null_member", f"[null,{menu_1}]"), ("empty", "[]"), ("blank", " ")):
        package_id = await admin.created(
            "/system/tenant-package/create", {"name": f"it 历史套餐 {key} {tag}", "status": 0, "menuIds": [menu_1]}
        )
        await env.sql("UPDATE system_tenant_package SET menu_ids = :m WHERE id = :id", m=column, id=package_id)
        packages[key] = package_id
    got = {
        key: (await admin.call("GET", "/system/tenant-package/get", id=pid))["data"] for key, pid in packages.items()
    }
    assert {key: value["menuIds"] for key, value in got.items()} == {
        "null_member": [None, menu_1],
        "empty": [],
        "blank": None,
    }

    (last_role,) = (await env.sql("SELECT COALESCE(MAX(id), 0) FROM system_role"))[0]
    (last_log,) = (await env.sql("SELECT COALESCE(MAX(id), 0) FROM system_operate_log"))[0]
    body = tenant_body("it-hist-" + tag, packages["null_member"])
    assert await admin.call("POST", "/system/tenant/create", body) == SYSTEM_ERROR
    assert await env.sql("SELECT id FROM system_tenant WHERE name = :n", n=body["name"]) == []
    assert await env.sql("SELECT id FROM system_users WHERE username = :u", u=body["username"]) == []
    assert await env.sql("SELECT id FROM system_role WHERE id > :id", id=last_role) == []
    assert await env.sql("SELECT id FROM system_operate_log WHERE id > :id", id=last_log) == []

    # 空数组、空白文本的套餐与 Java 一样能创建租户，管理员角色没有菜单
    for key in ("empty", "blank"):
        created = await admin.created("/system/tenant/create", tenant_body(f"it-hist-{key}-{tag}", packages[key]))
        (role_id,) = (
            await env.sql("SELECT id FROM system_role WHERE tenant_id = :t AND code = 'tenant_admin'", t=created)
        )[0]
        assert await role_menus(env, role_id) == []

    # 租户换入含 null 的套餐：整体回滚，套餐编号与角色菜单不变
    normal = await admin.created(
        "/system/tenant-package/create", {"name": "it 正常套餐 " + tag, "status": 0, "menuIds": [menu_2]}
    )
    name = "it-hist-switch-" + tag
    tenant_id = await admin.created("/system/tenant/create", tenant_body(name, normal))
    (admin_role,) = (
        await env.sql("SELECT id FROM system_role WHERE tenant_id = :t AND code = 'tenant_admin'", t=tenant_id)
    )[0]
    update = {key: value for key, value in tenant_body(name, normal).items() if key not in ("username", "password")}
    switched = {**update, "id": tenant_id, "packageId": packages["null_member"]}
    assert await admin.call("PUT", "/system/tenant/update", switched) == SYSTEM_ERROR
    assert await env.sql("SELECT package_id FROM system_tenant WHERE id = :id", id=tenant_id) == [(normal,)]
    assert await role_menus(env, admin_role) == [menu_2]

    # 修改历史套餐：库里含 null 与请求不相等（CollUtil.isEqualList），按请求写入，不再含 null
    assert await admin.call(
        "PUT",
        "/system/tenant-package/update",
        {"id": packages["null_member"], "name": f"it 历史套餐 null_member {tag}", "status": 0, "menuIds": [menu_1]},
    ) == ok(True)
    assert await env.sql("SELECT menu_ids FROM system_tenant_package WHERE id = :id", id=packages["null_member"]) == [
        (f"[{menu_1}]",)
    ]


async def test_tenant_permission_codes(env: Env) -> None:
    tenant_id = await env.create_tenant()
    user: Admin = await granted_user(env, tenant_id, ("system:tenant:query",))
    # 参数错误先于权限：缺必填字段返回 400，参数合法才轮到 403
    assert await user.call("POST", "/system/tenant/create", {"name": "x"}) == error(
        400, "请求参数不正确:联系人不能为空"
    )
    assert await user.call("POST", "/system/tenant/create", tenant_body("x" + suffix(), 1)) == FORBIDDEN
    assert await user.call("POST", "/system/tenant/create", {**tenant_body("x", 1), "username": None}) == error(
        400, "请求参数不正确:用户账号、密码不能为空"
    )
    assert await user.call("DELETE", "/system/tenant/delete") == error(400, "请求参数缺失:id")
    assert await user.call("DELETE", "/system/tenant/delete", id=1) == FORBIDDEN
    assert (await user.call("GET", "/system/tenant/page", pageNo=1, pageSize=10))["code"] == 0
    assert await user.call("GET", "/system/tenant/page", pageNo=1, pageSize=0) == error(
        400, "请求参数不正确:每页条数最小值为 1"
    )
    assert await user.call("GET", "/system/tenant-package/page", pageNo=1, pageSize=10) == FORBIDDEN
    # 只需登录
    assert (await user.call("GET", "/system/tenant-package/simple-list"))["code"] == 0
