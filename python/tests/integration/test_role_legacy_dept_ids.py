"""Java 写入的角色自定义数据范围含 null 成员（`[null]`、`[42,null]`）时的读取（跨语言复核：Java 可以持久化含 null
的 Set<Long>）。同 Java 9be291b8（公共 E2E HistoricalNullSetTest）：读取角色原样返回 null 成员（HashSet 顺序，null
在 0 号桶），分页照常；计算部门数据权限时 DeptDataPermissionRule 拆箱 null 失败，按系统异常返回。"""

from __future__ import annotations

import pytest

from app.framework.common.util.collection import hash_set_order

from .conftest import Env
from .test_system_admin import Admin, dept_body, granted_user, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

PERMS = ("system:dept:query",)
SYSTEM_ERROR = {"code": 500, "data": None, "msg": "系统异常"}


async def role_of(env: Env, user: Admin) -> int:
    rows = await env.sql("SELECT role_id FROM system_user_role WHERE user_id = :u AND deleted = 0", u=user.user_id)
    assert len(rows) == 1
    return int(rows[0][0])


async def test_legacy_null_members_are_kept(env: Env) -> None:
    admin = await super_admin(env)
    own = await admin.created("/system/dept/create", dept_body("自己"))
    other = await admin.created("/system/dept/create", dept_body("其它"))

    for stored, shown in (("[null]", [None]), (f"[{other},null]", hash_set_order([other, None]))):
        user = await granted_user(env, admin.tenant_id, PERMS, data_scope=2, dept_id=own, scope_dept_ids=stored)
        assert await user.call("GET", "/system/dept/list") == SYSTEM_ERROR
        got = await admin.call("GET", "/system/role/get", id=await role_of(env, user))
        assert got["code"] == 0 and got["data"]["dataScopeDeptIds"] == shown, got
    page = await admin.call("GET", "/system/role/page", pageSize=100)
    assert page["code"] == 0, page
