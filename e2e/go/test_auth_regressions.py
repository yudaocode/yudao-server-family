"""P0 源码评审后补的真实库回归（主实例）：普通角色与两个租户的权限、刷新令牌在锁内判过期、停用或删除用户的刷新、
刷新令牌当访问令牌用、Servlet 表单参数取令牌、重复用户名、未匹配路由的租户守卫、登录日志的审计字段与 IP 列宽、
经登录接口的 JSON 标量与 UTF-16 长度。

断言来源（Java 基线 9be291b8）：PermissionServiceImpl#hasAnyPermissions（不看菜单状态）、AuthController#getPermissionInfo
（filterDisableMenus）、OAuth2TokenServiceImpl#refreshAccessToken / checkAccessToken（getAccessToken 回退刷新令牌）、
SecurityFrameworkUtils#obtainAuthorization（request.getParameter）、AdminUserMapper#selectByUsername（selectOne）、
TenantSecurityWebFilter、DefaultDBFieldHandler、Jackson 2.21.4 实跑（output/go/jackson-probe）。
有意的差异（停用、删除用户的刷新返回「无效的刷新令牌」，IP 截断到列宽，权限不缓存）见 go/AGENTS.md「与 Java 的差异」。
"""

import json
import secrets
import unittest
import urllib.parse

from e2e_support import (create_menu, create_role, create_tenant, create_user, grant_menu, grant_role, redis_get,
                         request, root_admin, run_sql, sql_string)
from test_auth_login import LOGIN, PERMISSION_INFO, UNAUTHORIZED, bearer, login, login_body, tenant_headers

REFRESH = "/admin-api/system/auth/refresh-token?refreshToken="
LOGOUT = "/admin-api/system/auth/logout"
SIMPLE_LIST = "/admin-api/system/tenant/simple-list"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}
SYSTEM_ERROR = {"code": 500, "msg": "系统异常", "data": None}
INVALID_REFRESH = {"code": 400, "msg": "无效的刷新令牌", "data": None}


def suffix():
    return secrets.token_hex(3)


def refresh(token, tenant_id):
    return request("POST", REFRESH + token, headers=tenant_headers(tenant_id))


def token_rows(refresh_token):
    """该刷新令牌及其访问令牌的 (类型, deleted)。"""
    return run_sql(
        "SELECT 'refresh', CAST(deleted AS SIGNED) FROM system_oauth2_refresh_token "
        f"WHERE refresh_token = {sql_string(refresh_token)} UNION ALL "
        "SELECT 'access', CAST(deleted AS SIGNED) FROM system_oauth2_access_token "
        f"WHERE refresh_token = {sql_string(refresh_token)} ORDER BY 1;")


class OrdinaryRoleTest(unittest.TestCase):
    maxDiff = None

    def test_permission_info_and_visit_with_two_tenants(self):
        tag = suffix()
        tenant_a, tenant_b = create_tenant("e2e-role-a-" + tag), create_tenant("e2e-role-b-" + tag)
        username = "e2erole" + tag
        user_id = create_user(tenant_a, username, "pass1234")
        menu_ok = create_menu("e2e 菜单 " + tag, f"e2e:{tag}:query", path="/e2e-" + tag, component="e2e/index",
                              component_name="E2e" + tag, icon="ep:menu", keep_alive=False, sort=1)
        menu_off = create_menu("e2e 停用菜单 " + tag, f"e2e:{tag}:off", status=1)
        menu_button = create_menu("e2e 按钮 " + tag, f"e2e:{tag}:button", menu_type=3)
        menu_of_disabled_role = create_menu("e2e 停用角色的菜单 " + tag, f"e2e:{tag}:disabled-role")
        menu_cross = create_menu("e2e 跨租户菜单 " + tag, f"e2e:{tag}:cross")
        # 停用状态的 system:tenant:visit 菜单：hasAnyPermissions 不看菜单状态，照样授予切换租户
        menu_visit = create_menu("e2e 切换租户 " + tag, "system:tenant:visit", menu_type=3, status=1)
        role = create_role(tenant_a, "e2e_ops_" + tag)
        role_off = create_role(tenant_a, "e2e_off_" + tag, status=1)
        role_b = create_role(tenant_b, "e2e_b_" + tag)
        grant_role(user_id, role, tenant_a)
        grant_role(user_id, role_off, tenant_a)
        # 跨租户的关联行：用户在 A，关联行写在 B，不授予任何东西
        grant_role(user_id, role_b, tenant_b)
        for menu in (menu_ok, menu_off, menu_button, menu_visit):
            grant_menu(role, menu, tenant_a)
        grant_menu(role_off, menu_of_disabled_role, tenant_a)
        grant_menu(role, menu_cross, tenant_b)
        grant_menu(role_b, menu_cross, tenant_b)

        body = login(username, "pass1234", headers=tenant_headers(tenant_a))
        self.assertEqual(body["code"], 0, body)
        access = body["data"]["accessToken"]
        info = request("GET", PERMISSION_INFO, headers=bearer(access, tenant_a))
        self.assertEqual(info["code"], 0, info)
        self.assertEqual(info["data"]["roles"], ["e2e_ops_" + tag])
        # 停用菜单剔除；按钮只进权限不进菜单树；停用角色、跨租户关联行都不授予
        self.assertEqual(sorted(info["data"]["permissions"]), sorted([f"e2e:{tag}:query", f"e2e:{tag}:button"]))
        self.assertEqual(info["data"]["menus"], [{
            "id": int(menu_ok), "parentId": 0, "name": "e2e 菜单 " + tag, "path": "/e2e-" + tag,
            "component": "e2e/index", "componentName": "E2e" + tag, "icon": "ep:menu", "visible": True,
            "keepAlive": False, "alwaysShow": True, "children": None}])

        # 切换租户：权限在用户自己的租户内判定
        visit = {**bearer(access, tenant_a), "visit-tenant-id": tenant_b}
        self.assertEqual(request("GET", SIMPLE_LIST, headers=visit)["code"], 0)
        self.assertEqual(request("GET", "/admin-api/system/none", headers=visit),
                         {"code": 404, "msg": "请求地址不存在:admin-api/system/none", "data": None})
        # 角色停用后（不缓存，立即生效）不能再切换，权限信息也没有角色
        run_sql(f"UPDATE system_role SET status = 1 WHERE id = {role};")
        no_visit = {"code": 403, "msg": "您无权切换租户", "data": None}
        self.assertEqual(request("GET", SIMPLE_LIST, headers=visit), no_visit)
        # 未匹配的路由同样先过切换租户的校验；方法不匹配不过
        self.assertEqual(request("GET", "/admin-api/system/none", headers=visit), no_visit)
        self.assertEqual(request("GET", LOGIN, headers=visit)["code"], 405)
        info = request("GET", PERMISSION_INFO, headers=bearer(access, tenant_a))
        self.assertEqual((info["data"]["roles"], info["data"]["permissions"], info["data"]["menus"]), ([], [], []))
        # 令牌属于 A，带 B 的租户头访问
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(access, tenant_b)),
                         {"code": 403, "msg": "您无权访问该租户的数据", "data": None})


class RefreshTokenTest(unittest.TestCase):
    maxDiff = None

    def new_user(self):
        tag = suffix()
        tenant_id = create_tenant("e2e-refresh-" + tag)
        username = "e2eref" + tag
        user_id = create_user(tenant_id, username, "pass1234")
        return tenant_id, username, user_id

    def login(self, tenant_id, username):
        body = login(username, "pass1234", headers=tenant_headers(tenant_id))
        self.assertEqual(body["code"], 0, body)
        return body["data"]["accessToken"], body["data"]["refreshToken"]

    def test_expired_refresh_token_is_removed(self):
        tenant_id, username, user_id = self.new_user()
        access, refresh_token = self.login(tenant_id, username)
        refreshed = refresh(refresh_token, tenant_id)
        self.assertEqual(refreshed["code"], 0, refreshed)
        second = refreshed["data"]["accessToken"]
        self.assertIsNotNone(redis_get("oauth2_access_token:" + second))
        # 刷新令牌当访问令牌用：未过期时可以访问（Java getAccessToken 回退）
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(refresh_token, tenant_id))["code"], 0)
        run_sql("UPDATE system_oauth2_refresh_token SET expires_time = '2020-01-01 00:00:00' "
                f"WHERE refresh_token = {sql_string(refresh_token)};")
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(refresh_token, tenant_id)), UNAUTHORIZED)
        # 过期优先于用户状态：用户停用也按过期处理（删除该组令牌）
        run_sql(f"UPDATE system_users SET status = 1 WHERE id = {user_id};")
        self.assertEqual(refresh(refresh_token, tenant_id), {"code": 401, "msg": "刷新令牌已过期", "data": None})
        self.assertEqual(token_rows(refresh_token), [["access", "1"], ["access", "1"], ["refresh", "1"]])
        for token in (access, second):
            self.assertIsNone(redis_get("oauth2_access_token:" + token))
            self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(token, tenant_id)), UNAUTHORIZED)
        self.assertEqual(refresh(refresh_token, tenant_id), INVALID_REFRESH)

    def test_disabled_or_deleted_user_cannot_refresh(self):
        # 有意差异：Java 刷新不看用户状态（停用照常签发、删除时 NPE 500）；Go 返回「无效的刷新令牌」
        tenant_id, username, user_id = self.new_user()
        access, refresh_token = self.login(tenant_id, username)
        run_sql(f"UPDATE system_users SET status = 1 WHERE id = {user_id};")
        self.assertEqual(refresh(refresh_token, tenant_id), INVALID_REFRESH)
        # 刷新令牌与已签发的访问令牌不受影响（与 Java 一致，访问令牌校验不看用户状态）
        self.assertEqual(token_rows(refresh_token), [["access", "0"], ["refresh", "0"]])
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(access, tenant_id))["code"], 0)
        run_sql(f"UPDATE system_users SET status = 0, deleted = b'1' WHERE id = {user_id};")
        self.assertEqual(refresh(refresh_token, tenant_id), INVALID_REFRESH)
        # 用户已删除：权限信息 data 为 null（Java getPermissionInfo 对 null 用户返回 success(null)）
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(access, tenant_id)),
                         {"code": 0, "msg": "", "data": None})
        run_sql(f"UPDATE system_users SET deleted = b'0' WHERE id = {user_id};")
        self.assertEqual(refresh(refresh_token, tenant_id)["code"], 0)


class ParameterTokenTest(unittest.TestCase):
    maxDiff = None

    def test_logout_reads_form_body_and_query_wins(self):
        tag = suffix()
        tenant_id = create_tenant("e2e-form-" + tag)
        username = "e2eform" + tag
        user_id = create_user(tenant_id, username, "pass1234")
        first = login(username, "pass1234", headers=tenant_headers(tenant_id))["data"]["accessToken"]
        second = login(username, "pass1234", headers=tenant_headers(tenant_id))["data"]["accessToken"]
        # 查询串与表单体同名时取查询串（Servlet getParameter）：查询串里是无效令牌，什么都不删
        out = request("POST", LOGOUT + "?token=not-a-token", headers={**tenant_headers(tenant_id), **FORM},
                      data=urllib.parse.urlencode({"token": second}).encode())
        self.assertEqual(out, {"code": 0, "msg": "", "data": True})
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(second, tenant_id))["code"], 0)
        # 只在表单体里：按 token 参数退出
        out = request("POST", LOGOUT, headers={**tenant_headers(tenant_id), **FORM},
                      data=urllib.parse.urlencode({"token": first}).encode())
        self.assertEqual(out, {"code": 0, "msg": "", "data": True})
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(first, tenant_id)), UNAUTHORIZED)
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(second, tenant_id))["code"], 0)
        # 登出日志的创建者是本次请求的登录用户（表单令牌同样完成认证）
        self.assertEqual(run_sql(f"SELECT log_type, creator, updater FROM system_login_log WHERE tenant_id = {tenant_id} "
                                 "AND log_type = 200;"), [["200", str(user_id), str(user_id)]])
        # JSON 请求体里的 token 不是参数
        out = request("POST", LOGOUT, headers=tenant_headers(tenant_id), body={"token": second})
        self.assertEqual(out["data"], True)
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(second, tenant_id))["code"], 0)


class UsernameAndAuditTest(unittest.TestCase):
    maxDiff = None

    def test_duplicate_username_in_tenant(self):
        tag = suffix()
        tenant_id = create_tenant("e2e-dup-" + tag)
        username = "e2edup" + tag
        create_user(tenant_id, username, "pass1234")
        duplicate = create_user(tenant_id, username, "pass1234")
        # Java selectOne 查到多行抛 TooManyResultsException：系统异常，不记登录日志
        self.assertEqual(login(username, "pass1234", headers=tenant_headers(tenant_id)), SYSTEM_ERROR)
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_login_log WHERE tenant_id = {tenant_id};"), [["0"]])
        run_sql(f"UPDATE system_users SET deleted = b'1' WHERE id = {duplicate};")
        self.assertEqual(login(username, "pass1234", headers=tenant_headers(tenant_id))["code"], 0)

    def test_login_audit_fields_and_ip_width(self):
        tag = suffix()
        root = root_admin()
        username = "e2eaudit" + tag
        user_id = create_user(root["tenant_id"], username, "pass1234")
        long_ip = "1" * 60
        body = login(username, "pass1234", headers={**tenant_headers(), "X-Forwarded-For": f"unknown, {long_ip}"})
        self.assertEqual(body["code"], 0, body)
        # 匿名登录：creator、updater 不写，取列默认值空串；IP 截断到列宽 50
        self.assertEqual(run_sql(f"SELECT user_ip, creator, updater FROM system_login_log WHERE tenant_id = "
                                 f"{root['tenant_id']} AND username = {sql_string(username)} ORDER BY id DESC LIMIT 1;"),
                         [["1" * 50, "", ""]])
        self.assertEqual(run_sql(f"SELECT login_ip, updater FROM system_users WHERE id = {user_id};"), [["1" * 50, ""]])
        # 带着别人的有效令牌登录：审计字段是请求里的登录用户
        caller = login()["data"]["accessToken"]
        body = request("POST", LOGIN, headers=bearer(caller), body=login_body(username, "pass1234"))
        self.assertEqual(body["code"], 0, body)
        self.assertEqual(run_sql(f"SELECT creator, updater FROM system_login_log WHERE tenant_id = {root['tenant_id']} "
                                 f"AND username = {sql_string(username)} ORDER BY id DESC LIMIT 1;"),
                         [[str(root["user_id"]), str(root["user_id"])]])
        self.assertEqual(run_sql(f"SELECT updater FROM system_users WHERE id = {user_id};"), [[str(root["user_id"])]])


class UnknownRouteTenantTest(unittest.TestCase):
    maxDiff = None

    def test_unknown_route_and_method_pass_tenant_guard(self):
        tag = suffix()
        name = "e2e-route-" + tag
        tenant_id = create_tenant(name)
        other = create_tenant("e2e-route-other-" + tag)
        create_user(tenant_id, "e2eroute" + tag, "pass1234")
        access = login("e2eroute" + tag, "pass1234", headers=tenant_headers(tenant_id))["data"]["accessToken"]
        forbidden = {"code": 403, "msg": "您无权访问该租户的数据", "data": None}
        self.assertEqual(request("GET", "/admin-api/system/none", headers=bearer(access, other)), forbidden)
        self.assertEqual(request("GET", LOGIN, headers=bearer(access, other)), forbidden)
        run_sql(f"UPDATE system_tenant SET status = 1 WHERE id = {tenant_id};")
        disabled = {"code": 1002015001, "msg": f"名字为【{name}】的租户已被禁用", "data": None}
        self.assertEqual(request("GET", "/admin-api/system/none", headers=bearer(access, tenant_id)), disabled)
        self.assertEqual(request("GET", LOGIN, headers=bearer(access, tenant_id)), disabled)
        # 忽略租户的路径（按路径判断，不分方法）：方法不匹配时不校验租户状态
        self.assertEqual(request("POST", SIMPLE_LIST, headers=bearer(access, tenant_id)),
                         {"code": 405, "msg": "请求方法不正确:Request method 'POST' is not supported", "data": None})
        # 匿名仍是 401
        self.assertEqual(request("GET", "/admin-api/system/none", headers=tenant_headers(tenant_id)), UNAUTHORIZED)


class LoginJSONTest(unittest.TestCase):
    """经登录接口验证 JSON 标量与长度（Jackson 2.21.4 实跑的结论，见 go/AGENTS.md「JSON 标量」）。"""
    maxDiff = None

    def post(self, data):
        return request("POST", LOGIN, headers={**tenant_headers(), "Content-Type": "application/json"},
                       data=data.encode("utf-8"))

    def test_scalars_and_trailing_input(self):
        root = root_admin()
        prefix = f'{{"username":{json.dumps(root["username"])},"password":"abcd"'
        self.assertEqual(self.post(prefix + ',"socialType":"12.3"}'),
                         {"code": 400, "msg": "请求参数类型错误:12.3", "data": None})
        self.assertEqual(self.post(prefix + ',"socialType":3000000000}'), SYSTEM_ERROR)
        self.assertEqual(self.post(prefix + ',"socialType":2147483647.5}'), SYSTEM_ERROR)
        self.assertEqual(self.post(prefix + ',"socialType":" 11 "}'),
                         {"code": 400, "msg": "请求参数不正确:必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]",
                          "data": None})
        self.assertEqual(self.post(prefix + ',"socialType":10.9,"socialCode":""}'),
                         {"code": 400, "msg": "请求参数不正确:授权码不能为空", "data": None})
        self.assertEqual(self.post(prefix + ',"username":["x"]}'),
                         {"code": 400, "msg": "请求参数类型错误:username", "data": None})
        # "null" 字符串让 socialType 为 null；根对象之后的内容不解析
        body = login_body()
        body["socialType"] = "null"
        self.assertEqual(self.post(json.dumps(body) + " trailing garbage {")["code"], 0)

    def test_password_length_counts_utf16(self):
        root = root_admin()
        too_short = "\U0001F600a"  # 3 个 UTF-16 码元
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(),
                                 body={"username": root["username"], "password": too_short}),
                         {"code": 400, "msg": "请求参数不正确:密码长度为 4-16 位", "data": None})
        too_long = "\U0001F600" * 8 + "a"  # 17 个码元
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(),
                                 body={"username": root["username"], "password": too_long}),
                         {"code": 400, "msg": "请求参数不正确:密码长度为 4-16 位", "data": None})
        # 2 个 emoji 是 4 个码元：通过长度校验，按账号密码不正确处理
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(),
                                 body=login_body(password="\U0001F600" * 2))["code"], 1002000000)


if __name__ == "__main__":
    unittest.main()
