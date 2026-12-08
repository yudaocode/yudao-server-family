"""登录纵链的 HTTP E2E（主实例，blockPuzzle）：验证码 → 登录 → 权限信息 → 刷新 → 登出，以及租户、令牌隔离、
切换租户、跨域与请求校验。

所有账号与租户由用例现场创建（e2e_support.root_admin / create_tenant / create_admin），不依赖种子账号；
登录日志按本用例的租户与用户名精确查询。

断言来源（Java 基线 9be291b8）：AuthController、AdminAuthServiceImpl、OAuth2TokenServiceImpl（刷新不删除旧访问令牌，
issue #1332）、CaptchaController（AJ-Captcha 2.0.0 blockPuzzle）、TenantSecurityWebFilter、TenantVisitContextInterceptor、
GlobalExceptionHandler、YudaoWebAutoConfiguration#corsFilterBean；前端 yudao-ui-admin-vue3 登录页与 Verifition 组件的请求格式。
与 e2e/go/test_auth_login.py 的断言相同；刷新、退出只在令牌所属租户内进行，与 Rust、Go 同属家族约定
（dotnet/AGENTS.md 第 8 节）；登录时绑定社交账号的差异见 dotnet/AGENTS.md「社交登录的差异」。
"""

import json
import secrets
import threading
import unittest

from e2e_support import (aes_encrypt, captcha_enabled, create_admin, create_tenant, create_user, redis_get,
                         redis_ttl, request, reused_ticket_code, root_admin, run_sql, sql_string)

LOGIN = "/admin-api/system/auth/login"
PERMISSION_INFO = "/admin-api/system/auth/get-permission-info"
UNAUTHORIZED = {"code": 401, "msg": "账号未登录", "data": None}


def tenant_headers(tenant_id=None):
    return {"tenant-id": str(tenant_id or root_admin()["tenant_id"])}


def new_challenge():
    body = request("POST", "/admin-api/system/captcha/get", body={"captchaType": "blockPuzzle"})
    assert body["repCode"] == "0000", body
    return body["repData"]["token"], body["repData"]["secretKey"]


def answer(token, dx=0.75):
    """滑块答案：正确坐标只能从本轮专用 Redis 读到（成功路径）。"""
    point = json.loads(redis_get("RUNNING:CAPTCHA:" + token))
    return json.dumps({"x": point["x"] + dx, "y": 5}, separators=(",", ":"))


def check(token, key, plain):
    return request("POST", "/admin-api/system/captcha/check",
                   body={"captchaType": "blockPuzzle", "pointJson": aes_encrypt(plain, key), "token": token})


def solve_block_puzzle():
    """按前端方式完成滑块：get → 计算坐标 → 加密坐标 check → 返回 captchaVerification。"""
    token, key = new_challenge()
    plain = answer(token)
    checked = check(token, key, plain)
    assert checked["repCode"] == "0000", checked
    return aes_encrypt(token + "---" + plain, key)


def login_body(username=None, password=None):
    root = root_admin()
    body = {"username": username or root["username"], "password": password or root["password"],
            "rememberMe": True, "tenantName": "x"}
    if captcha_enabled():
        body["captchaVerification"] = solve_block_puzzle()
    return body


def login(username=None, password=None, headers=None):
    return request("POST", LOGIN, headers=headers or tenant_headers(), body=login_body(username, password))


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
        self.assertEqual(body["msg"], "")
        self.assertEqual(list(body["data"]), ["userId", "accessToken", "refreshToken", "expiresTime"])
        access, refresh = body["data"]["accessToken"], body["data"]["refreshToken"]
        self.assertRegex(access, "^[0-9a-f]{32}$")
        self.assertRegex(refresh, "^[0-9a-f]{32}$")
        self.assertEqual(body["data"]["userId"], root["user_id"])
        self.assertIsInstance(body["data"]["expiresTime"], int)
        # Redis 缓存按 Java 格式写入：oauth2_access_token:{token}
        cached = json.loads(redis_get("oauth2_access_token:" + access))
        self.assertEqual((cached["accessToken"], cached["refreshToken"], cached["userId"], cached["userType"],
                          cached["tenantId"]), (access, refresh, root["user_id"], 2, int(root["tenant_id"])))
        self.assertGreater(redis_ttl("oauth2_access_token:" + access), 0)

        info = request("GET", PERMISSION_INFO, headers=bearer(access))
        self.assertEqual(info["code"], 0, info)
        self.assertEqual(list(info["data"]), ["user", "roles", "permissions", "menus"])
        # avatar、email 列默认值是空串（根 SQL），原样输出
        self.assertEqual(info["data"]["user"], {"id": root["user_id"], "nickname": root["username"], "avatar": "",
                                                "deptId": None, "username": root["username"], "email": ""})
        self.assertEqual(info["data"]["roles"], ["super_admin"])
        self.assertIn("system:user:query", info["data"]["permissions"])
        self.assertTrue(info["data"]["menus"])
        # 不带租户头时取令牌所属租户；令牌也可以放在 token 查询参数
        self.assertEqual(request("GET", PERMISSION_INFO, headers={"Authorization": "Bearer " + access})["code"], 0)
        self.assertEqual(request("GET", PERMISSION_INFO + "?token=" + access, headers=tenant_headers())["code"], 0)

        refreshed = request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh,
                            headers=tenant_headers())
        self.assertEqual(refreshed["code"], 0, refreshed)
        self.assertEqual(refreshed["data"]["refreshToken"], refresh)
        self.assertNotEqual(refreshed["data"]["accessToken"], access)
        # Java 刷新不吊销旧的访问令牌
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(access))["code"], 0)

        out = request("POST", "/admin-api/system/auth/logout", headers=bearer(access))
        self.assertEqual(out, {"code": 0, "msg": "", "data": True})
        for token in (access, refreshed["data"]["accessToken"], refresh):
            self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(token)), UNAUTHORIZED)
        self.assertIsNone(redis_get("oauth2_access_token:" + access))
        self.assertIsNone(redis_get("oauth2_access_token:" + refreshed["data"]["accessToken"]))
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
        # 缺参数
        self.assertEqual(request("POST", "/admin-api/system/auth/refresh-token", headers=tenant_headers()),
                         {"code": 400, "msg": "请求参数缺失:refreshToken", "data": None})

    def test_login_records_user_state(self):
        root = root_admin()
        before = run_sql(f"SELECT COUNT(*) FROM system_login_log WHERE tenant_id = {root['tenant_id']};")[0][0]
        self.assertEqual(login()["code"], 0)
        row = run_sql(f"SELECT login_ip IS NOT NULL, login_date IS NOT NULL FROM system_users "
                      f"WHERE id = {root['user_id']};")
        self.assertEqual(row, [["1", "1"]])
        log = run_sql(f"SELECT user_type, user_id, trace_id, user_ip <> '' FROM system_login_log "
                      f"WHERE tenant_id = {root['tenant_id']} ORDER BY id DESC LIMIT 1;")
        self.assertEqual(log, [["2", str(root["user_id"]), "", "1"]])
        after = run_sql(f"SELECT COUNT(*) FROM system_login_log WHERE tenant_id = {root['tenant_id']};")[0][0]
        self.assertEqual(int(after), int(before) + 1)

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
        # 过期的访问令牌按匿名处理
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(access, tenant_a)), UNAUTHORIZED)
        self.assertEqual(request("POST", "/admin-api/system/auth/refresh-token?refreshToken=" + refresh,
                                 headers=tenant_headers(tenant_a))["code"], 0)

    def test_bad_password_disabled_user_and_tenant_rules(self):
        root = root_admin()
        body = {"username": root["username"], "password": "wrong123"}
        if captcha_enabled():
            self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body),
                             {"code": 400, "msg": "请求参数不正确:验证码不能为空", "data": None})
            body["captchaVerification"] = "x"
            self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body),
                             {"code": 1002000004, "msg": "验证码不正确，原因：验证码已失效，请重新获取", "data": None})
            self.assertEqual(login_logs(root["tenant_id"], root["username"])[0], ["100", "31"])
            body["captchaVerification"] = solve_block_puzzle()
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body),
                         {"code": 1002000000, "msg": "登录失败，账号密码不正确", "data": None})
        self.assertEqual(login_logs(root["tenant_id"], root["username"])[0], ["100", "10"])
        # 租户不在请求里：先于验证码与账号校验
        self.assertEqual(request("POST", LOGIN, body=body),
                         {"code": 400, "msg": "请求的租户标识未传递，请进行排查", "data": None})
        suffix = secrets.token_hex(3)
        name = "e2e 禁用租户 " + suffix
        disabled = create_tenant(name, status=1)
        self.assertEqual(request("POST", LOGIN, headers={"tenant-id": disabled}, body=body),
                         {"code": 1002015001, "msg": f"名字为【{name}】的租户已被禁用", "data": None})
        expired_name = "e2e 过期租户 " + suffix
        expired = create_tenant(expired_name, expire="2020-01-01 00:00:00")
        self.assertEqual(request("POST", LOGIN, headers={"tenant-id": expired}, body=body),
                         {"code": 1002015002, "msg": f"名字为【{expired_name}】的租户已过期", "data": None})
        self.assertEqual(request("POST", LOGIN, headers={"tenant-id": "987654321"}, body=body),
                         {"code": 1002015000, "msg": "租户不存在", "data": None})
        # 账号被禁用：密码正确时才判断状态
        create_user(root["tenant_id"], "e2eoff" + suffix, "pass1234", status=1)
        self.assertEqual(login("e2eoff" + suffix, "pass1234"),
                         {"code": 1002000001, "msg": "登录失败，账号被禁用", "data": None})
        self.assertEqual(login_logs(root["tenant_id"], "e2eoff" + suffix), [["100", "20"]])
        # 用户名只在本租户内查找
        self.assertEqual(login(root["username"], root["password"], headers=tenant_headers(create_tenant(
            "e2e-empty-" + suffix)))["code"], 1002000000)

    def test_login_log_page_and_detail(self):
        # LoginLogController / LoginLogMapper#selectPage：账号模糊、status 成功 / 失败、按编号倒序，按租户隔离
        suffix = secrets.token_hex(3)
        tenant = create_tenant("e2e-loginlog-" + suffix)
        username = "e2ell" + suffix
        create_admin(tenant, username, "pass1234")
        token = login(username, "pass1234", headers=tenant_headers(tenant))["data"]["accessToken"]
        self.assertEqual(login(username, "wrong123", headers=tenant_headers(tenant))["code"], 1002000000)
        path = f"/admin-api/system/login-log/page?pageNo=1&pageSize=10&username={username[:8]}"
        page = request("GET", path, headers=bearer(token, tenant))
        self.assertEqual(page["code"], 0, page)
        self.assertEqual(page["data"]["total"], 2)
        self.assertEqual([(row["logType"], row["result"], row["username"]) for row in page["data"]["list"]],
                         [(100, 10, username), (100, 0, username)])
        ids = [row["id"] for row in page["data"]["list"]]
        self.assertGreater(ids[0], ids[1])
        for status, expected in (("true", [ids[1]]), ("false", [ids[0]])):
            listed = request("GET", path + "&status=" + status, headers=bearer(token, tenant))["data"]["list"]
            self.assertEqual([row["id"] for row in listed], expected)
        detail = request("GET", f"/admin-api/system/login-log/get?id={ids[1]}", headers=bearer(token, tenant))["data"]
        self.assertEqual(sorted(detail), ["createTime", "id", "logType", "result", "traceId", "userAgent", "userId",
                                          "userIp", "userType", "username"])
        self.assertEqual((detail["userType"], detail["traceId"]), (2, ""))
        self.assertIsInstance(detail["createTime"], int)
        # 根租户看不到这个租户的登录日志
        root_token = login()["data"]["accessToken"]
        self.assertEqual(request("GET", path, headers=bearer(root_token))["data"], {"list": [], "total": 0})
        self.assertEqual(request("GET", f"/admin-api/system/login-log/get?id={ids[1]}", headers=bearer(root_token)),
                         {"code": 0, "msg": "", "data": None})

    def test_request_validation(self):
        cases = [
            ({"username": "", "password": "admin123"}, "请求参数不正确:登录账号不能为空"),
            ({"username": "ab", "password": "admin123"}, "请求参数不正确:账号长度为 4-30 位"),
            ({"username": "ab_cd", "password": "admin123"}, "请求参数不正确:账号格式为数字以及字母"),
            ({"username": "admin", "password": "123"}, "请求参数不正确:密码长度为 4-16 位"),
            ({"username": "admin", "password": "admin123", "socialType": 11}, "请求参数不正确:必须在指定范围 "
                                                                              "[10, 20, 30, 31, 32, 34, 40, 50, 60]"),
            ({"username": "admin", "password": "admin123", "socialType": 10}, "请求参数不正确:授权码不能为空"),
            ({"username": "admin", "password": {"x": 1}}, "请求参数类型错误:password"),
        ]
        for body, message in cases:
            with self.subTest(body=body):
                self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body),
                                 {"code": 400, "msg": message, "data": None})
        self.assertEqual(request("POST", LOGIN, headers={**tenant_headers(), "Content-Type": "text/plain"}, data=b"x"),
                         {"code": 400, "msg": "请求类型不正确:Content-Type 'text/plain' is not supported",
                          "data": None})
        self.assertEqual(request("POST", LOGIN, headers={**tenant_headers(), "Content-Type": "application/json"}),
                         {"code": 400, "msg": "请求参数类型错误: request body 缺失", "data": None})
        self.assertEqual(request("POST", LOGIN, headers={**tenant_headers(), "Content-Type": "application/json"},
                                 data=b"{"), {"code": 500, "msg": "系统异常", "data": None})

    def test_social_binding_after_password(self):
        # 登录时带社交参数：先校验账号密码，再绑定；本租户没有该平台的社交客户端时报授权失败、不签发令牌。
        # 完整的绑定流程见 test_system_social.py
        body = login_body()
        body.update({"socialType": 10, "socialCode": "c", "socialState": "s"})
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body),
                         {"code": 1_002_018_000, "msg": "社交授权失败，原因是：社交平台未配置", "data": None})
        body = login_body(password="wrong-pass")
        body.update({"socialType": 10, "socialCode": "c", "socialState": "s"})
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body)["code"], 1_002_000_000)
        body = login_body()
        body.update({"socialType": 10, "socialCode": "c" * 257, "socialState": "s"})
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body),
                         {"code": 400, "msg": "请求参数不正确:授权码长度不能超过 256 个字符", "data": None})

    def test_cross_tenant_token_is_rejected(self):
        body = login()
        self.assertEqual(body["code"], 0, body)
        other = create_tenant("e2e-other-" + secrets.token_hex(3))
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(body["data"]["accessToken"], other)),
                         {"code": 403, "msg": "您无权访问该租户的数据", "data": None})
        # 免登录接口带上别的租户的令牌同样拒绝
        self.assertEqual(request("GET", "/admin-api/system/tenant/simple-list",
                                 headers=bearer(body["data"]["accessToken"], other)),
                         {"code": 403, "msg": "您无权访问该租户的数据", "data": None})

    def test_visit_tenant(self):
        suffix = secrets.token_hex(3)
        target = create_tenant("e2e-visit-" + suffix)
        create_user(target, "e2eplain" + suffix, "pass1234")
        token = login()["data"]["accessToken"]
        visit = {**bearer(token), "visit-tenant-id": target}
        # 超级管理员拥有 system:tenant:visit
        self.assertEqual(request("GET", "/admin-api/system/tenant/simple-list", headers=visit)["code"], 0)
        # 认证接口不处理切换租户
        info = request("GET", PERMISSION_INFO, headers=visit)
        self.assertEqual(info["data"]["user"]["id"], root_admin()["user_id"])
        # 没有 system:tenant:visit 的用户
        plain = login("e2eplain" + suffix, "pass1234", headers=tenant_headers(target))["data"]["accessToken"]
        self.assertEqual(request("GET", "/admin-api/system/tenant/simple-list",
                                 headers={**bearer(plain, target), "visit-tenant-id": root_admin()["tenant_id"]}),
                         {"code": 403, "msg": "您无权切换租户", "data": None})
        self.assertEqual(request("GET", PERMISSION_INFO,
                                 headers={**bearer(plain, target), "visit-tenant-id": root_admin()["tenant_id"]})
                         ["data"]["roles"], [])

    def test_unknown_route_and_method(self):
        self.assertEqual(request("GET", "/admin-api/system/none"), UNAUTHORIZED)
        token = login()["data"]["accessToken"]
        self.assertEqual(request("GET", "/admin-api/system/none", headers=bearer(token)),
                         {"code": 404, "msg": "请求地址不存在:admin-api/system/none", "data": None})
        self.assertEqual(request("GET", LOGIN, headers=bearer(token)),
                         {"code": 405, "msg": "请求方法不正确:Request method 'GET' is not supported", "data": None})
        # Spring MVC 路径区分大小写、不匹配多余的结尾斜杠：按未匹配的路由处理，不能进到接口
        self.assertEqual(request("GET", "/ADMIN-API/system/auth/get-permission-info"), UNAUTHORIZED)
        self.assertEqual(request("GET", "/ADMIN-API/system/auth/get-permission-info", headers=bearer(token)),
                         {"code": 404, "msg": "请求地址不存在:ADMIN-API/system/auth/get-permission-info", "data": None})
        self.assertEqual(request("GET", PERMISSION_INFO + "/", headers=bearer(token)),
                         {"code": 404, "msg": "请求地址不存在:admin-api/system/auth/get-permission-info/", "data": None})
        self.assertEqual(request("GET", "/Admin-Api/system/auth/login", headers=bearer(token)),
                         {"code": 404, "msg": "请求地址不存在:Admin-Api/system/auth/login", "data": None})

    def test_cors_preflight_and_actual_request(self):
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
        # 实际请求（含被安全层拒绝的、业务异常与系统异常）同样带上跨域头：Java 的 CorsFilter 在过滤器链最前写头
        origin = {"Origin": "http://localhost:3000"}
        bad_login = {"username": "e2ecorsnobody", "password": "wrong-pass"}
        if captcha_enabled():
            bad_login["captchaVerification"] = solve_block_puzzle()
        cases = [
            ("GET", PERMISSION_INFO, origin, None, UNAUTHORIZED),
            ("POST", LOGIN, {**origin, **tenant_headers(), "Content-Type": "application/json"},
             json.dumps(bad_login).encode("utf-8"),
             {"code": 1002000000, "msg": "登录失败，账号密码不正确", "data": None}),
            ("POST", LOGIN, {**origin, **tenant_headers(), "Content-Type": "application/json"}, b"{",
             {"code": 500, "msg": "系统异常", "data": None}),
        ]
        for method, path, request_headers, data, expected in cases:
            with self.subTest(path=path, expected=expected["code"]):
                status, headers, payload = request(method, path, headers=request_headers, data=data, raw=True)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(payload), expected)
                self.assertEqual(headers.get("Access-Control-Allow-Origin"), "http://localhost:3000")
                self.assertEqual(headers.get("Access-Control-Allow-Credentials"), "true")


class CaptchaTest(unittest.TestCase):
    """blockPuzzle 的失败、重放、命名空间与并发路径。

    关闭验证码（YUDAO_CAPTCHA_ENABLE=false）时验证码接口照常工作（Java CaptchaController 不看该开关），
    只有登录不再校验票据。
    """

    def test_get_shape_and_ttl(self):
        body = request("POST", "/admin-api/system/captcha/get", body={"captchaType": "blockPuzzle"})
        self.assertEqual((body["repCode"], body["repMsg"], body["success"]), ("0000", None, True))
        data = body["repData"]
        self.assertRegex(data["token"], "^[0-9a-f]{32}$")
        self.assertRegex(data["secretKey"], "^[A-Za-z0-9]{16}$")
        self.assertTrue(data["originalImageBase64"] and data["jigsawImageBase64"])
        self.assertIsNone(data["wordList"])
        self.assertEqual(data["result"], False)
        self.assertLessEqual(redis_ttl("RUNNING:CAPTCHA:" + data["token"]), 120)
        point = json.loads(redis_get("RUNNING:CAPTCHA:" + data["token"]))
        self.assertTrue(200 <= point["x"] < 263 and point["y"] == 5, point)

    def test_wrong_point_replay_and_namespace(self):
        token, key = new_challenge()
        # 偏出容差：失败，且挑战已消费，不能用正确答案重试
        self.assertEqual(check(token, key, '{"x":-2147483648,"y":5}')["repCode"], "6111")
        self.assertEqual(check(token, key, '{"x":250,"y":5}'),
                         {"repCode": "6110", "repMsg": "验证码已失效，请重新获取", "repData": None, "success": False})
        # 非本服务生成的 token：一律失效（与二级票据的 key 空间隔离）
        self.assertEqual(check("second-" + "a" * 24, key, '{"x":1,"y":5}')["repCode"], "6110")
        # 成功时回显请求并置 result=true；二级票据存 180 秒
        token, key = new_challenge()
        plain = answer(token)
        checked = check(token, key, plain)
        self.assertEqual((checked["repCode"], checked["repData"]["result"], checked["repData"]["token"]),
                         ("0000", True, token))
        verification = aes_encrypt(token + "---" + plain, key)
        self.assertEqual(redis_get("RUNNING:CAPTCHA:second-" + verification), token)
        self.assertLessEqual(redis_ttl("RUNNING:CAPTCHA:second-" + verification), 180)
        # 开启验证码时票据只能用于一次登录
        root = root_admin()
        body = {"username": root["username"], "password": root["password"], "captchaVerification": verification}
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body)["code"], 0)
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body)["code"], reused_ticket_code())
        if not captcha_enabled():
            # 关闭时登录不消费票据，二级票据仍在
            self.assertEqual(redis_get("RUNNING:CAPTCHA:second-" + verification), token)

    def test_concurrent_checks_issue_one_ticket(self):
        token, key = new_challenge()
        plain = answer(token)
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

    def test_concurrent_logins_use_ticket_once(self):
        root = root_admin()
        body = {"username": root["username"], "password": root["password"],
                "captchaVerification": solve_block_puzzle()}
        codes = []

        def submit():
            codes.append(request("POST", LOGIN, headers=tenant_headers(), body=body)["code"])

        threads = [threading.Thread(target=submit) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        expected = [0] * 6 if not captcha_enabled() else [0] + [1002000004] * 5
        self.assertEqual(sorted(codes), expected, codes)


if __name__ == "__main__":
    unittest.main()
