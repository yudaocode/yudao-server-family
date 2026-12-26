"""查重遇到多行的真库集成：Java 各 Mapper 的查重方法都是 selectOne，库里已有两行同值时 MyBatis 抛
TooManyResultsException，全局异常处理按系统异常返回，且不写入新行。

覆盖：DeptMapper#selectByParentIdAndName、PostMapper#selectByName、DictTypeMapper#selectByName、
DictDataMapper#selectByDictTypeAndValue、RoleMapper#selectByName、MenuMapper#selectByParentIdAndName、
AdminUserMapper#selectByMobile（含短信验证码的发送与找回密码）、TenantPackageMapper#selectByName、
ConfigMapper#selectByKey、OAuth2ClientMapper#selectByClientId、MailTemplateMapper#selectByCode、
SmsTemplateMapper#selectByCode。重复行只能由直接写库产生（这些列没有唯一索引）。
"""

from __future__ import annotations

from typing import Any

import pytest

from .conftest import Env
from .test_system_admin import SYSTEM_ERROR, Admin, suffix, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


async def count(env: Env, statement: str, **params: Any) -> int:
    return int((await env.sql(statement, **params))[0][0])


async def assert_rejected(admin: Admin, method: str, path: str, body: dict[str, Any]) -> None:
    assert await admin.call(method, path, body) == SYSTEM_ERROR


async def test_dept_post_role_user_duplicates(env: Env) -> None:
    admin = await super_admin(env)
    tenant, tag = admin.tenant_id, suffix()

    dept_sql = "INSERT INTO system_dept (name, parent_id, sort, status, tenant_id) VALUES (:n, 0, 0, 0, :t)"
    dept_id = await env.insert(dept_sql, n="部门" + tag, t=tenant)
    await env.insert(dept_sql, n="部门" + tag, t=tenant)
    dept_body = {"name": "部门" + tag, "parentId": 0, "sort": 1, "status": 0}
    await assert_rejected(admin, "POST", "/system/dept/create", dept_body)
    await assert_rejected(admin, "PUT", "/system/dept/update", {**dept_body, "id": dept_id})
    count_dept = "SELECT COUNT(*) FROM system_dept WHERE name = :n AND deleted = 0"
    assert await count(env, count_dept, n="部门" + tag) == 2
    assert await count(env, "SELECT COUNT(*) FROM system_dept WHERE id = :i AND sort = 0", i=dept_id) == 1

    post_sql = "INSERT INTO system_post (code, name, sort, status, tenant_id) VALUES (:c, :n, 0, 0, :t)"
    post_id = await env.insert(post_sql, c="a" + tag, n="岗位" + tag, t=tenant)
    await env.insert(post_sql, c="b" + tag, n="岗位" + tag, t=tenant)
    body = {"name": "岗位" + tag, "code": "c" + tag, "sort": 0, "status": 0}
    await assert_rejected(admin, "POST", "/system/post/create", body)
    await assert_rejected(admin, "PUT", "/system/post/update", {**body, "id": post_id, "code": "a" + tag})
    assert await count(env, "SELECT COUNT(*) FROM system_post WHERE name = :n", n="岗位" + tag) == 2

    role_sql = (
        "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) "
        "VALUES (:n, :c, 0, 1, '', 0, 2, :t)"
    )
    await env.insert(role_sql, n="角色" + tag, c="a_" + tag, t=tenant)
    await env.insert(role_sql, n="角色" + tag, c="b_" + tag, t=tenant)
    await assert_rejected(
        admin, "POST", "/system/role/create", {"name": "角色" + tag, "code": "c_" + tag, "sort": 0, "status": 0}
    )
    assert await count(env, "SELECT COUNT(*) FROM system_role WHERE name = :n", n="角色" + tag) == 2

    mobile = "139" + str(int(tag, 16) % 100_000_000).zfill(8)
    user_sql = (
        "INSERT INTO system_users (username, password, nickname, mobile, status, tenant_id) "
        "VALUES (:u, '', 'it', :m, 0, :t)"
    )
    await env.insert(user_sql, u="ma" + tag, m=mobile, t=tenant)
    await env.insert(user_sql, u="mb" + tag, m=mobile, t=tenant)
    await assert_rejected(
        admin,
        "POST",
        "/system/user/create",
        {"username": "mc" + tag, "nickname": "测试", "password": "123456", "mobile": mobile},
    )
    assert await count(env, "SELECT COUNT(*) FROM system_users WHERE mobile = :m", m=mobile) == 2
    # 短信验证码：发送前按手机号查用户、找回密码按手机号查用户，都按系统异常，不写验证码
    await assert_rejected(admin, "POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 21})
    reset = {"mobile": mobile, "code": "123456", "password": "123456"}
    await assert_rejected(admin, "POST", "/system/auth/reset-password", reset)
    assert await count(env, "SELECT COUNT(*) FROM system_sms_code WHERE mobile = :m", m=mobile) == 0


async def test_global_table_duplicates(env: Env) -> None:
    admin = await super_admin(env)
    tag = suffix()

    await env.insert("INSERT INTO system_dict_type (name, type) VALUES (:n, :t)", n="类型" + tag, t="a_" + tag)
    await env.insert("INSERT INTO system_dict_type (name, type) VALUES (:n, :t)", n="类型" + tag, t="b_" + tag)
    await assert_rejected(
        admin, "POST", "/system/dict-type/create", {"name": "类型" + tag, "type": "c_" + tag, "status": 0}
    )
    assert await count(env, "SELECT COUNT(*) FROM system_dict_type WHERE name = :n", n="类型" + tag) == 2

    dict_type = "d_" + tag
    await admin.created("/system/dict-type/create", {"name": "字典" + tag, "type": dict_type, "status": 0})
    data_sql = "INSERT INTO system_dict_data (sort, label, value, dict_type, status) VALUES (0, :l, '1', :t, 0)"
    await env.insert(data_sql, l="甲", t=dict_type)
    await env.insert(data_sql, l="乙", t=dict_type)
    await assert_rejected(
        admin,
        "POST",
        "/system/dict-data/create",
        {"sort": 0, "label": "丙", "value": "1", "dictType": dict_type, "status": 0},
    )
    assert await count(env, "SELECT COUNT(*) FROM system_dict_data WHERE dict_type = :t", t=dict_type) == 2

    menu_sql = "INSERT INTO system_menu (name, type, parent_id) VALUES (:n, 1, 0)"
    await env.insert(menu_sql, n="菜单" + tag)
    await env.insert(menu_sql, n="菜单" + tag)
    await assert_rejected(
        admin,
        "POST",
        "/system/menu/create",
        {"name": "菜单" + tag, "type": 1, "sort": 0, "parentId": 0, "status": 0, "path": "/it-" + tag},
    )
    assert await count(env, "SELECT COUNT(*) FROM system_menu WHERE name = :n", n="菜单" + tag) == 2

    package_sql = "INSERT INTO system_tenant_package (name, status, menu_ids) VALUES (:n, 0, '[]')"
    await env.insert(package_sql, n="套餐" + tag)
    await env.insert(package_sql, n="套餐" + tag)
    await assert_rejected(
        admin, "POST", "/system/tenant-package/create", {"name": "套餐" + tag, "status": 0, "menuIds": []}
    )
    assert await count(env, "SELECT COUNT(*) FROM system_tenant_package WHERE name = :n", n="套餐" + tag) == 2

    config_sql = (
        "INSERT INTO infra_config (category, type, name, config_key, value, visible) "
        f"VALUES ('it', 2, 'it', :k, :v, {env.flag(True)})"
    )
    config_id = await env.insert(config_sql, k="it.dup." + tag, v="one")
    await env.insert(config_sql, k="it.dup." + tag, v="two")
    config_body = {"category": "it", "name": "it", "key": "it.dup." + tag, "value": "three", "visible": True}
    await assert_rejected(admin, "POST", "/infra/config/create", config_body)
    await assert_rejected(admin, "PUT", "/infra/config/update", {**config_body, "id": config_id})
    rows = await env.sql("SELECT value FROM infra_config WHERE config_key = :k ORDER BY id", k="it.dup." + tag)
    assert [row[0] for row in rows] == ["one", "two"]

    client_sql = (
        "INSERT INTO system_oauth2_client (client_id, secret, name, logo, status, access_token_validity_seconds, "
        "refresh_token_validity_seconds, redirect_uris, authorized_grant_types) "
        "VALUES (:c, 's', :n, 'https://a.example.com/l.png', 0, 1800, 43200, '[]', '[\"password\"]')"
    )
    client_row = await env.insert(client_sql, c="it-" + tag, n="one")
    await env.insert(client_sql, c="it-" + tag, n="two")
    client_body = {
        "clientId": "it-" + tag,
        "secret": "s",
        "name": "three",
        "logo": "https://a.example.com/l.png",
        "status": 0,
        "accessTokenValiditySeconds": 1800,
        "refreshTokenValiditySeconds": 43200,
        "redirectUris": [],
        "authorizedGrantTypes": ["password"],
    }
    await assert_rejected(admin, "POST", "/system/oauth2-client/create", client_body)
    await assert_rejected(admin, "PUT", "/system/oauth2-client/update", {**client_body, "id": client_row})
    rows = await env.sql("SELECT name FROM system_oauth2_client WHERE client_id = :c ORDER BY id", c="it-" + tag)
    assert [row[0] for row in rows] == ["one", "two"]

    # 邮件模板编码（MailTemplateMapper#selectByCode）：创建与发送都按系统异常，不写模板与日志
    mail_sql = (
        "INSERT INTO system_mail_template (name, code, account_id, title, content, params, status) "
        "VALUES (:n, :c, 1, 't', 'x', '[]', 0)"
    )
    await env.insert(mail_sql, n="one", c="it-" + tag)
    await env.insert(mail_sql, n="two", c="it-" + tag)
    mail_body = {"name": "three", "code": "it-" + tag, "accountId": 1, "title": "t", "content": "x", "status": 0}
    await assert_rejected(admin, "POST", "/system/mail-template/create", mail_body)
    send_body = {"toMails": ["to@example.com"], "templateCode": "it-" + tag, "templateParams": {}}
    await assert_rejected(admin, "POST", "/system/mail-template/send-mail", send_body)
    assert await count(env, "SELECT COUNT(*) FROM system_mail_template WHERE code = :c", c="it-" + tag) == 2
    assert await count(env, "SELECT COUNT(*) FROM system_mail_log WHERE template_code = :c", c="it-" + tag) == 0

    # 短信模板编码（SmsTemplateMapper#selectByCode）：创建与发送都按系统异常，不写模板与日志
    channel = await env.insert(
        "INSERT INTO system_sms_channel (signature, code, status, api_key) VALUES ('it', 'DEBUG_DING_TALK', 0, 'k')"
    )
    sms_sql = (
        "INSERT INTO system_sms_template (type, status, code, name, content, params, api_template_id, channel_id, "
        "channel_code) VALUES (1, 0, :c, :n, 'x', '[]', 'tpl', :ch, 'DEBUG_DING_TALK')"
    )
    await env.insert(sms_sql, c="it-" + tag, n="one", ch=channel)
    await env.insert(sms_sql, c="it-" + tag, n="two", ch=channel)
    sms_body = {
        "type": 1,
        "status": 0,
        "code": "it-" + tag,
        "name": "three",
        "content": "x",
        "apiTemplateId": "tpl",
        "channelId": channel,
    }
    await assert_rejected(admin, "POST", "/system/sms-template/create", sms_body)
    sms_send = {"mobile": "13900000000", "templateCode": "it-" + tag, "templateParams": {}}
    await assert_rejected(admin, "POST", "/system/sms-template/send-sms", sms_send)
    assert await count(env, "SELECT COUNT(*) FROM system_sms_template WHERE code = :c", c="it-" + tag) == 2
    assert await count(env, "SELECT COUNT(*) FROM system_sms_log WHERE template_code = :c", c="it-" + tag) == 0
