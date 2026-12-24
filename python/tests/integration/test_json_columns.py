"""精简列表遇到不合法 JSON 列的真库集成：Java 查询整行时解析 params、menu_ids、post_ids，任何一行不合法都按系统异常。

不合法的内容只能由直接写库产生。模板与套餐不分租户，用完即删，不影响后面读取全部启用数据的用例。
"""

from __future__ import annotations

import pytest

from .conftest import Env
from .test_system_admin import SYSTEM_ERROR, ok, suffix, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

INSERTS = {
    "notify-template": "INSERT INTO system_notify_template (name, code, type, nickname, content, params, status) "
    "VALUES (:n, :n, 1, 'it', 'x', '[{}]', 0)",
    "mail-template": "INSERT INTO system_mail_template (name, code, account_id, title, content, params, status) "
    "VALUES (:n, :n, 1, 't', 'x', '[{}]', 0)",
    "sms-template": "INSERT INTO system_sms_template (type, status, code, name, content, params, api_template_id, "
    "channel_id, channel_code) VALUES (1, 0, :n, :n, 'x', '[{}]', 'tpl', 1, 'DEBUG_DING_TALK')",
    "tenant-package": "INSERT INTO system_tenant_package (name, status, menu_ids) VALUES (:n, 0, '[{}]')",
}


@pytest.mark.parametrize("name", INSERTS)
async def test_shared_simple_list_rejects_malformed_column(env: Env, name: str) -> None:
    admin = await super_admin(env)
    path = f"/system/{name}/simple-list"
    assert (await admin.call("GET", path))["code"] == 0
    row_id = await env.insert(INSERTS[name], n="it_json_" + suffix())
    try:
        assert await admin.call("GET", path) == SYSTEM_ERROR
    finally:
        await env.sql(f"DELETE FROM system_{name.replace('-', '_')} WHERE id = :id", id=row_id)
    assert (await admin.call("GET", path))["code"] == 0


async def test_user_simple_list_rejects_malformed_post_ids(env: Env) -> None:
    admin = await super_admin(env)
    other = await super_admin(env)
    assert [row["id"] for row in (await admin.call("GET", "/system/user/simple-list"))["data"]] == [admin.user_id]
    await env.sql("UPDATE system_users SET post_ids = '[{}]' WHERE id = :id", id=admin.user_id)
    assert await admin.call("GET", "/system/user/simple-list") == SYSTEM_ERROR
    assert await admin.call("GET", "/system/user/get-simple", id=admin.user_id) == SYSTEM_ERROR
    # 只影响本租户
    assert await other.call("GET", "/system/user/get-simple", id=admin.user_id) == ok(None)
    assert (await other.call("GET", "/system/user/simple-list"))["code"] == 0


async def test_profile_rejects_malformed_role_dept_ids(env: Env) -> None:
    """个人信息的角色来自 RoleService#getRoleListFromCache，查询整行时解析 data_scope_dept_ids。"""
    admin = await super_admin(env)
    path = "/system/user/profile/get"
    assert (await admin.call("GET", path))["code"] == 0
    await env.sql("UPDATE system_role SET data_scope_dept_ids = '[{}]' WHERE tenant_id = :t", t=admin.tenant_id)
    assert await admin.call("GET", path) == SYSTEM_ERROR
