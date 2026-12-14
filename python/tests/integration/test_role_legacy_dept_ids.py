"""Java 写入的角色自定义数据范围含 null 成员（`[null]`、`[42,null]`）时的读取兼容（跨语言复核：Java 可以持久化含 null
的 Set<Long>）。读取角色与计算数据范围都丢弃 null、保留有效的部门编号，不因旧行报错。"""

from __future__ import annotations

import pytest

from .conftest import Env
from .test_system_admin import Admin, dept_body, granted_user, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

PERMS = ("system:dept:query",)


async def role_of(env: Env, user: Admin) -> int:
    rows = await env.sql("SELECT role_id FROM system_user_role WHERE user_id = :u AND deleted = 0", u=user.user_id)
    assert len(rows) == 1
    return int(rows[0][0])


async def visible(user: Admin) -> list[int]:
    result = await user.call("GET", "/system/dept/list")
    assert result["code"] == 0, result
    return sorted(item["id"] for item in result["data"])


async def test_legacy_null_members_are_dropped(env: Env) -> None:
    admin = await super_admin(env)
    own = await admin.created("/system/dept/create", dept_body("自己"))
    other = await admin.created("/system/dept/create", dept_body("其它"))

    # 只有 null：自定义范围为空，只看得到自己所在的部门
    only_null = await granted_user(env, admin.tenant_id, PERMS, data_scope=2, dept_id=own, scope_dept_ids="[null]")
    assert await visible(only_null) == [own]
    got = await admin.call("GET", "/system/role/get", id=await role_of(env, only_null))
    assert got["code"] == 0 and got["data"]["dataScopeDeptIds"] == [], got

    # 有效编号与 null 混在一起：保留有效编号
    mixed = await granted_user(env, admin.tenant_id, PERMS, data_scope=2, dept_id=own, scope_dept_ids=f"[{other},null]")
    assert await visible(mixed) == sorted([own, other])
    got = await admin.call("GET", "/system/role/get", id=await role_of(env, mixed))
    assert got["code"] == 0 and got["data"]["dataScopeDeptIds"] == [other], got
    page = await admin.call("GET", "/system/role/page", pageSize=100)
    assert page["code"] == 0, page
