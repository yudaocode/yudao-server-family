"""登录、权限、刷新与退出的 HTTP 断言。

依据 Java 9be291b8 的 AuthController、OAuth2TokenServiceImpl、TenantSecurityWebFilter 和
YudaoWebAutoConfiguration。跨租户刷新和退出按各语言记录的令牌归属约定验证。
"""

import secrets

from e2e_support import create_admin, create_tenant, request, root_admin, run_sql, sql_string

LOGIN = "/admin-api/system/auth/login"
PERMISSION_INFO = "/admin-api/system/auth/get-permission-info"
UNAUTHORIZED = {"code": 401, "msg": "账号未登录", "data": None}


def tenant_headers(tenant_id=None):
    return {"tenant-id": str(tenant_id or root_admin()["tenant_id"])}


def bearer(token, tenant_id=None):
    return {**tenant_headers(tenant_id), "Authorization": "Bearer " + token}


def login_logs(tenant_id, username):
    return run_sql(f"SELECT log_type, result FROM system_login_log WHERE tenant_id = {tenant_id} "
                   f"AND username = {sql_string(username)} ORDER BY id DESC;")


class LoginContract:
    """由各入口提供原有的 login 夹具，扩展断言沿用同一请求的返回值。"""

    maxDiff = None
    cross_tenant_paths = (PERMISSION_INFO,)

    def test_login_permission_refresh_logout(self):
        root = root_admin()
        body = self.login()
        self.assert_login(body, root)
        access, refresh = body["data"]["accessToken"], body["data"]["refreshToken"]
        info = request("GET", PERMISSION_INFO, headers=bearer(access))
        self.assert_permissions(info, root, access)
        refreshed = request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh,
                            headers=tenant_headers())
        self.assert_refresh(refreshed, access, refresh)
        self.assert_logout(access, refresh, refreshed["data"]["accessToken"])
        # 退出后刷新令牌也失效
        self.assertEqual(request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh,
                                 headers=tenant_headers()),
                         {"code": 400, "msg": "无效的刷新令牌", "data": None})
        logs = login_logs(root["tenant_id"], root["username"])
        self.assertEqual(logs[:2], [["200", "0"], ["100", "0"]])
        # 再次退出、无令牌退出、无效令牌退出：都返回 true，不再记日志
        for headers in (bearer(access), tenant_headers(), bearer("not-a-token")):
            self.assertEqual(request("POST", "/admin-api/system/auth/logout", headers=headers)["data"], True)
        self.assertEqual(login_logs(root["tenant_id"], root["username"]), logs)

    def assert_login(self, body, root):
        self.assertEqual(body["code"], 0, body)
        self.assertEqual(len(body["data"]["accessToken"]), 32)
        self.assertEqual(str(body["data"]["userId"]), str(root["user_id"]))

    def assert_permissions(self, info, root, access):
        self.assertEqual(info["code"], 0, info)
        self.assertEqual(info["data"]["user"]["username"], root["username"])
        self.assertIn("super_admin", info["data"]["roles"])
        self.assertTrue(info["data"]["menus"])
        self.assertIn("system:user:query", info["data"]["permissions"])

    def assert_refresh(self, refreshed, access, refresh):
        self.assertEqual(refreshed["code"], 0, refreshed)
        self.assertEqual(refreshed["data"]["refreshToken"], refresh)

    def assert_logout(self, access, refresh, new_access):
        out = request("POST", "/admin-api/system/auth/logout", headers=bearer(access))
        self.assertEqual(out, {"code": 0, "msg": "", "data": True})
        for token in (access, new_access, refresh):
            self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(token)), UNAUTHORIZED)

    def test_refresh_and_logout_stay_in_owning_tenant(self):
        suffix = secrets.token_hex(3)
        tenant_a, tenant_b = create_tenant("e2e-own-a-" + suffix), create_tenant("e2e-own-b-" + suffix)
        create_admin(tenant_a, "e2eowna" + suffix, "pass1234")
        body = self.login("e2eowna" + suffix, "pass1234", headers=tenant_headers(tenant_a))
        self.assertEqual(body["code"], 0, body)
        access, refresh = body["data"]["accessToken"], body["data"]["refreshToken"]
        # 刷新令牌不属于请求租户：不签发
        self.assertEqual(request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh,
                                 headers=tenant_headers(tenant_b)),
                         {"code": 400, "msg": "无效的刷新令牌", "data": None})
        # 访问令牌过期后以 B 的租户头退出：不吊销 A 的令牌、不在 B 记日志
        run_sql(f"UPDATE system_oauth2_access_token SET expires_time = '2020-01-01 00:00:00' "
                f"WHERE access_token = {sql_string(access)};")
        self.assertEqual(request("POST", "/admin-api/system/auth/logout", headers=bearer(access, tenant_b))["data"],
                         True)
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_login_log WHERE tenant_id = {tenant_b};"), [["0"]])
        self.assertEqual(run_sql(f"SELECT CAST(deleted AS SIGNED) FROM system_oauth2_refresh_token "
                                 f"WHERE refresh_token = {sql_string(refresh)};"), [["0"]])
        self.assert_owner_can_refresh(tenant_a, access, refresh)

    def assert_owner_can_refresh(self, tenant_a, access, refresh):
        self.assertEqual(request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh,
                                 headers=tenant_headers(tenant_a))["code"], 0)

    def test_cross_tenant_token_is_rejected(self):
        body = self.login()
        self.assertEqual(body["code"], 0, body)
        other = create_tenant("e2e-other-" + secrets.token_hex(3))
        for path in self.cross_tenant_paths:
            self.assertEqual(request("GET", path, headers=bearer(body["data"]["accessToken"], other)),
                             {"code": 403, "msg": "您无权访问该租户的数据", "data": None})

    def assert_cors_preflight(self):
        status, headers, payload = request(
            "OPTIONS", LOGIN,
            headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "content-type,tenant-id"},
            raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(payload, b"")
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "http://localhost:3000")
        self.assertEqual(headers.get("Access-Control-Allow-Credentials"), "true")
        self.assertEqual(headers.get("Access-Control-Allow-Methods"), "POST")
        self.assertEqual(headers.get("Access-Control-Allow-Headers"), "content-type,tenant-id")
        self.assertIsNone(headers.get("Access-Control-Max-Age"))
