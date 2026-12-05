"""登录纵链的 HTTP E2E：验证码 → 登录 → 权限信息 → 刷新 → 登出，以及租户、切换租户、跨域规则。

所有账号与租户由用例现场创建（e2e_support.root_admin / create_tenant / create_admin），不依赖种子账号；
登录日志按本用例的租户与用户名精确查询。

断言来源（Java 基线 9be291b8）：AuthController、AdminAuthServiceImpl、OAuth2TokenServiceImpl、CaptchaController
（AJ-Captcha 2.0.0 blockPuzzle）、TenantSecurityWebFilter、TenantVisitContextInterceptor、
YudaoWebAutoConfiguration#corsFilterBean；前端 yudao-ui-admin-vue3 的登录页与 Verifition 组件的请求格式。
有意的差异（跨租户刷新/退出、切换到无效租户）见 rust/AGENTS.md 第 14 节。
"""

import json
import secrets
import threading
import unittest

from e2e_support import (aes_encrypt, create_admin, create_tenant, redis_get, request, root_admin, run_sql,
                         server_env, sql_string)


def captcha_enabled():
    return server_env().get("YUDAO_CAPTCHA_ENABLE", "true") == "true"


def tenant_headers(tenant_id=None):
    return {"tenant-id": str(tenant_id or root_admin()["tenant_id"])}


def new_challenge():
    body = request("POST", "/admin-api/system/captcha/get", body={"captchaType": "blockPuzzle"})
    assert body["repCode"] == "0000", body
    return body["repData"]["token"], body["repData"]["secretKey"]


def answer(token, key, dx=0.75):
    """滑块答案：正确坐标只能从本轮专用 Redis 读到（成功路径）；失败与重放路径见 CaptchaTest。"""
    point = json.loads(redis_get("RUNNING:CAPTCHA:" + token))
    return json.dumps({"x": point["x"] + dx, "y": 5}, separators=(",", ":"))


def check(token, key, plain):
    return request("POST", "/admin-api/system/captcha/check",
                   body={"captchaType": "blockPuzzle", "pointJson": aes_encrypt(plain, key), "token": token})


def solve_block_puzzle():
    """按前端方式完成滑块：get → 计算坐标 → 加密坐标 check → 返回 captchaVerification。"""
    token, key = new_challenge()
    plain = answer(token, key)
    checked = check(token, key, plain)
    assert checked["repCode"] == "0000", checked
    return aes_encrypt(token + "---" + plain, key)


def login(username=None, password=None, headers=None):
    root = root_admin()
    body = {"username": username or root["username"], "password": password or root["password"],
            "rememberMe": True, "tenantName": "x"}
    if captcha_enabled():
        body["captchaVerification"] = solve_block_puzzle()
    return request("POST", "/admin-api/system/auth/login", headers=headers or tenant_headers(), body=body)


def bearer(token, tenant_id=None):
    return {**tenant_headers(tenant_id), "Authorization": "Bearer " + token}


def login_logs(tenant_id, username):
    return run_sql(f"SELECT log_type, result FROM system_login_log WHERE tenant_id = {tenant_id} "
                   f"AND username = {sql_string(username)} ORDER BY id DESC;")


class AuthLoginTest(unittest.TestCase):
    maxDiff = None

    def test_login_permission_refresh_logout(self):
        root = root_admin()
        body = login()
        self.assertEqual(body["code"], 0, body)
        access, refresh = body["data"]["accessToken"], body["data"]["refreshToken"]
        self.assertEqual(len(access), 32)
        self.assertEqual(str(body["data"]["userId"]), str(root["user_id"]))

        info = request("GET", "/admin-api/system/auth/get-permission-info", headers=bearer(access))
        self.assertEqual(info["code"], 0, info)
        self.assertEqual(info["data"]["user"]["username"], root["username"])
        self.assertIn("super_admin", info["data"]["roles"])
        self.assertTrue(info["data"]["menus"])
        self.assertIn("system:user:query", info["data"]["permissions"])

        refreshed = request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh,
                            headers=tenant_headers())
        self.assertEqual(refreshed["code"], 0, refreshed)
        self.assertEqual(refreshed["data"]["refreshToken"], refresh)

        out = request("POST", "/admin-api/system/auth/logout", headers=bearer(access))
        self.assertEqual(out, {"code": 0, "msg": "", "data": True})
        for token in (access, refreshed["data"]["accessToken"], refresh):
            self.assertEqual(request("GET", "/admin-api/system/auth/get-permission-info", headers=bearer(token)),
                             {"code": 401, "msg": "账号未登录", "data": None})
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

    def test_refresh_and_logout_stay_in_owning_tenant(self):
        suffix = secrets.token_hex(3)
        tenant_a, tenant_b = create_tenant("e2e-own-a-" + suffix), create_tenant("e2e-own-b-" + suffix)
        create_admin(tenant_a, "e2eowna" + suffix, "pass1234")
        body = login("e2eowna" + suffix, "pass1234", headers=tenant_headers(tenant_a))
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
        self.assertEqual(request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh,
                                 headers=tenant_headers(tenant_a))["code"], 0)

    def test_bad_password_and_tenant_rules(self):
        root = root_admin()
        body = {"username": root["username"], "password": "wrong123", "captchaVerification": "x"}
        if not captcha_enabled():
            response = request("POST", "/admin-api/system/auth/login", headers=tenant_headers(), body=body)
            self.assertEqual(response, {"code": 1002000000, "msg": "登录失败，账号密码不正确", "data": None})
        else:
            response = request("POST", "/admin-api/system/auth/login", headers=tenant_headers(), body=body)
            self.assertEqual(response, {"code": 1002000004, "msg": "验证码不正确，原因：验证码已失效，请重新获取",
                                        "data": None})
            body["captchaVerification"] = solve_block_puzzle()
            response = request("POST", "/admin-api/system/auth/login", headers=tenant_headers(), body=body)
            self.assertEqual(response["code"], 1002000000)
        self.assertEqual(request("POST", "/admin-api/system/auth/login", body=body),
                         {"code": 400, "msg": "请求的租户标识未传递，请进行排查", "data": None})
        name = "e2e 禁用租户 " + secrets.token_hex(3)
        tenant_id = create_tenant(name, status=1)
        response = request("POST", "/admin-api/system/auth/login", headers={"tenant-id": tenant_id}, body=body)
        self.assertEqual(response, {"code": 1002015001, "msg": f"名字为【{name}】的租户已被禁用", "data": None})

    def test_cross_tenant_token_is_rejected(self):
        body = login()
        self.assertEqual(body["code"], 0, body)
        other = create_tenant("e2e-other-" + secrets.token_hex(3))
        self.assertEqual(request("GET", "/admin-api/system/auth/get-permission-info",
                                 headers=bearer(body["data"]["accessToken"], other)),
                         {"code": 403, "msg": "您无权访问该租户的数据", "data": None})

    def test_visit_tenant(self):
        suffix = secrets.token_hex(3)
        target = create_tenant("e2e-visit-" + suffix)
        create_admin(target, "e2evisit" + suffix, "pass1234")
        disabled = create_tenant("e2e-visit-off-" + suffix, status=1)
        token = login()["data"]["accessToken"]
        page = "/admin-api/system/user/page?pageNo=1&pageSize=10&username=e2evisit" + suffix
        body = request("GET", page, headers={**bearer(token), "visit-tenant-id": target})
        self.assertEqual(body["code"], 0, body)
        self.assertEqual([user["username"] for user in body["data"]["list"]], ["e2evisit" + suffix])
        body = request("GET", page, headers={**bearer(token), "visit-tenant-id": disabled})
        self.assertEqual(body["code"], 1002015001, body)
        # 没有 system:tenant:visit 的用户
        run_sql("INSERT INTO system_users (username, password, nickname, status, tenant_id) VALUES "
                f"('e2eplain{suffix}', (SELECT password FROM (SELECT password FROM system_users WHERE username = "
                f"'e2evisit{suffix}') t), 'plain', 0, {target});")
        plain = login("e2eplain" + suffix, "pass1234", headers=tenant_headers(target))["data"]["accessToken"]
        body = request("GET", page, headers={**bearer(plain, target), "visit-tenant-id": root_admin()["tenant_id"]})
        self.assertEqual(body, {"code": 403, "msg": "您无权切换租户", "data": None})

    def test_pre_login_tenant_endpoints(self):
        suffix = secrets.token_hex(3)
        website = f"e2e-{suffix}.example:3000"
        name = "e2e-site-" + suffix
        tenant_id = create_tenant(name, website=website)
        body = request("GET", "/admin-api/system/tenant/simple-list")
        self.assertEqual(body["code"], 0)
        self.assertIn({"id": int(tenant_id), "name": name, "contactName": None, "contactMobile": None,
                       "status": None, "websites": None, "packageId": None, "expireTime": None,
                       "accountCount": None, "createTime": None}, body["data"])
        body = request("GET", "/admin-api/system/tenant/get-by-website?website=" + website)
        self.assertEqual(body["data"]["id"], int(tenant_id))
        body = request("GET", "/admin-api/system/tenant/get-by-website?website=http://x")
        self.assertEqual(body, {"code": 400, "msg": "请求参数不正确:网站域名格式不正确", "data": None})

    def test_cors_preflight(self):
        status, headers, payload = request(
            "OPTIONS", "/admin-api/system/auth/login",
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


class CaptchaTest(unittest.TestCase):
    """验证码的失败、重放与并发路径（不读 Redis 的部分）以及一次成功路径。"""

    def test_wrong_point_replay_and_namespace(self):
        if not captcha_enabled():
            self.skipTest("服务未开启验证码")
        token, key = new_challenge()
        # 偏出容差：失败，且挑战已消费，不能用正确答案重试
        self.assertEqual(check(token, key, '{"x":-2147483648,"y":5}')["repCode"], "6111")
        self.assertEqual(check(token, key, '{"x":250,"y":5}')["repCode"], "6110")
        # 非本服务生成的 token：一律失效（与二级票据的 key 空间隔离）
        self.assertEqual(check("second-" + "a" * 24, key, '{"x":1,"y":5}')["repCode"], "6110")
        # 成功一次后：票据只能用于一次登录
        verification = solve_block_puzzle()
        root = root_admin()
        body = {"username": root["username"], "password": root["password"], "captchaVerification": verification}
        self.assertEqual(request("POST", "/admin-api/system/auth/login", headers=tenant_headers(), body=body)["code"], 0)
        self.assertEqual(request("POST", "/admin-api/system/auth/login", headers=tenant_headers(), body=body)["code"],
                         1002000004)

    def test_concurrent_checks_issue_one_ticket(self):
        if not captcha_enabled():
            self.skipTest("服务未开启验证码")
        token, key = new_challenge()
        plain = answer(token, key)
        results = []

        def submit():
            results.append(check(token, key, plain)["repCode"])

        threads = [threading.Thread(target=submit) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(results.count("0000"), 1, results)
        self.assertEqual(results.count("6110"), 7, results)


if __name__ == "__main__":
    unittest.main()
