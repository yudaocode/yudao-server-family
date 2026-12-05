"""社交客户端、授权地址、社交登录与绑定的 HTTP E2E。

本用例不访问任何社交平台：只覆盖不联网的路径（客户端增删改查、授权地址与 Redis state、state 校验、未配置、
回调地址校验、解绑与查询）。钉钉、企业微信、微信公众号、微信小程序的授权码换取用户、绑定与登录由 rust 集成测试
tests/social.rs 的本地平台服务覆盖；真实平台账号未参与。
Rust 有意偏离：凭据只取启用的社交客户端（不内置 yaml 示例密钥）；支付宝小程序不支持；绑定接口与认证接口的访问日志
不记授权码。
断言来源（Java 基线 9be291b8）：SocialClientController、SocialUserController、AuthController#socialLogin/socialQuickLogin，
SocialClientServiceImpl#getAuthorizeUrl/buildAuthRequest/validateSocialClientUnique，SocialUserServiceImpl#unbindSocialUser，
JustAuth AuthDefaultRequest#authorize/login、AuthChecker。
"""

import re
import secrets
import unittest
import urllib.parse

from e2e_support import redis_get, request, root_admin
from test_auth_login import bearer, captcha_enabled, login, solve_block_puzzle, tenant_headers
from test_system_admin import ok

DING_ID = "dinge2e"


def admin_headers():
    return bearer(ok(login())["accessToken"])


def client_body(name, social_type, client_id, secret, status=0, user_type=2):
    return {"name": name, "socialType": social_type, "userType": user_type, "clientId": client_id,
            "clientSecret": secret, "status": status}


def authorize(social_type, redirect_uri):
    return request("GET", f"/admin-api/system/auth/social-auth-redirect?type={social_type}&redirectUri="
                   + urllib.parse.quote(redirect_uri, safe=""), headers=tenant_headers())


def state_of(url):
    return re.search(r"[?&]state=([0-9a-f]+)", url).group(1)


class SocialTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.headers = admin_headers()
        # 每个平台每种用户类型只能有一个客户端：本类只建一次
        for body in (client_body("钉钉", 20, DING_ID, "ding-secret"),
                     client_body("Gitee", 10, "gitee&id", "gitee-secret"),
                     client_body("QQ", 50, "qq", "qq-secret", status=1),
                     client_body("小程序", 34, "wxmini", "mini-secret")):
            created = request("POST", "/admin-api/system/social-client/create", headers=cls.headers, body=body)
            if created["code"] != 1_002_018_211:
                ok(created)

    def test_client_crud_and_validation(self):
        headers = self.headers
        bad = client_body("企业微信", 30, "ww", "secret")
        body = request("POST", "/admin-api/system/social-client/create", headers=headers, body=bad)
        self.assertEqual(body["msg"], "请求参数不正确:agentId 不能为空", body)
        bad["name"] = None
        bad["agentId"] = "1000004"
        body = request("POST", "/admin-api/system/social-client/create", headers=headers, body=bad)
        self.assertEqual(body["msg"], "请求参数不正确:应用名不能为空", body)
        body = request("POST", "/admin-api/system/social-client/create", headers=headers,
                       body=client_body("钉钉 2", 20, "x", "y"))
        self.assertEqual(body["code"], 1_002_018_211, body)

        name = "e2e-社交-" + secrets.token_hex(3)
        created = ok(request("POST", "/admin-api/system/social-client/create", headers=headers,
                             body=client_body(name, 60, "weibo", "weibo-secret", user_type=1)))
        client = ok(request("GET", f"/admin-api/system/social-client/get?id={created}", headers=headers))
        self.assertEqual((client["name"], client["socialType"], client["userType"], client["clientSecret"]),
                         (name, 60, 1, "weibo-secret"))
        page = ok(request("GET", "/admin-api/system/social-client/page?pageNo=1&pageSize=10&name="
                          + urllib.parse.quote(name), headers=headers))
        self.assertEqual([int(item["id"]) for item in page["list"]], [int(created)])
        update = client_body(name + "-改", 60, "weibo", "weibo-secret", user_type=1)
        update["id"] = created
        self.assertTrue(ok(request("PUT", "/admin-api/system/social-client/update", headers=headers, body=update)))
        self.assertEqual(ok(request("GET", f"/admin-api/system/social-client/get?id={created}",
                                    headers=headers))["name"], name + "-改")
        self.assertTrue(ok(request("DELETE", f"/admin-api/system/social-client/delete?id={created}", headers=headers)))
        body = request("DELETE", f"/admin-api/system/social-client/delete?id={created}", headers=headers)
        self.assertEqual(body["code"], 1_002_018_210, body)

    def test_authorize_url_and_state(self):
        body = authorize(20, "http://127.0.0.1/social-login?type=20")
        url = ok(body)
        state = state_of(url)
        self.assertEqual(len(state), 32)
        self.assertEqual(url, "https://login.dingtalk.com/oauth2/challenge.htm?response_type=code&client_id="
                         + DING_ID + "&scope=openid&redirect_uri=http://127.0.0.1/social-login?type=20&prompt=consent"
                         "&org_type=&corpId=&exclusiveLogin=false&exclusiveCorpId=&state=" + state)
        # 值为「租户:用户类型:平台:社交客户端编号」，登录时须一致（JustAuth 的值为 state 本身）
        self.assertRegex(redis_get("social_auth_state:" + state),
                         "^" + re.escape(str(tenant_headers()["tenant-id"])) + r":2:20:\d+$")
        url = ok(authorize(10, "https://example.com/cb"))
        self.assertTrue(url.startswith("https://gitee.com/oauth/authorize?response_type=code&client_id=gitee%26id"
                                       "&redirect_uri=https://example.com/cb&state="), url)
        self.assertTrue(url.endswith("&scope=user_info"), url)

        for social_type, reason in ((50, "社交平台未配置"), (31, "社交平台未配置"), (99, "社交平台未开启")):
            body = authorize(social_type, "http://127.0.0.1/cb")
            self.assertEqual(body["code"], 1_002_018_000, body)
            self.assertEqual(body["msg"], "社交授权失败，原因是：" + reason, body)
        body = authorize(10, "javascript:alert(1)")
        self.assertEqual(body["msg"], "社交授权失败，原因是：Illegal redirect uri [GITEE]", body)
        self.assertEqual(authorize(34, "http://127.0.0.1/cb")["code"], 500)
        body = request("GET", "/admin-api/system/auth/social-auth-redirect?type=20", headers=tenant_headers())
        self.assertEqual(body["code"], 400, body)

    def test_login_and_bind_reject_without_network(self):
        body = request("POST", "/admin-api/system/auth/social-login", headers=tenant_headers(),
                       body={"type": 20, "code": "e2e-code", "state": "not-cached"})
        self.assertEqual(body["msg"], "社交授权失败，原因是：Illegal state [DINGTALK_V2]", body)
        body = request("POST", "/admin-api/system/auth/social-login", headers=tenant_headers(),
                       body={"type": 20, "code": "", "state": "x"})
        self.assertEqual(body["msg"], "请求参数不正确:授权码不能为空", body)
        state = state_of(ok(authorize(10, "http://127.0.0.1/cb")))
        body = request("POST", "/admin-api/system/auth/social-login", headers=tenant_headers(),
                       body={"type": 10, "code": "e2e-code", "state": state})
        self.assertEqual(body["msg"], "社交授权失败，原因是：Illegal redirect uri [GITEE]", body)
        # 另一平台生成的 state：不通过，也不被消耗（比较一致才删除）
        gitee_state = state_of(ok(authorize(10, "http://127.0.0.1/cb")))
        body = request("POST", "/admin-api/system/auth/social-login", headers=tenant_headers(),
                       body={"type": 20, "code": "e2e-code", "state": gitee_state})
        self.assertEqual(body["msg"], "社交授权失败，原因是：Illegal state [DINGTALK_V2]", body)
        self.assertIsNotNone(redis_get("social_auth_state:" + gitee_state))

        body = request("POST", "/admin-api/system/social-user/bind", headers=self.headers,
                       body={"type": 20, "code": "e2e-bind-code", "state": "not-cached"})
        self.assertEqual(body["msg"], "社交授权失败，原因是：Illegal state [DINGTALK_V2]", body)
        # 账号密码登录时带社交平台：绑定失败则登录失败
        root = root_admin()
        login_body = {"username": root["username"], "password": root["password"], "socialType": 50,
                      "socialCode": "e2e-code", "socialState": "s"}
        if captcha_enabled():
            login_body["captchaVerification"] = solve_block_puzzle()
        body = request("POST", "/admin-api/system/auth/login", headers=tenant_headers(), body=login_body)
        self.assertEqual(body["msg"], "社交授权失败，原因是：社交平台未配置", body)

        self.assertEqual(ok(request("GET", "/admin-api/system/social-user/get-bind-list", headers=self.headers)), [])
        body = request("DELETE", "/admin-api/system/social-user/unbind", headers=self.headers, body={})
        self.assertEqual(body["code"], 1_002_018_001, body)
        page = ok(request("GET", "/admin-api/system/social-user/page?pageNo=1&pageSize=10", headers=self.headers))
        self.assertEqual(page["total"], 0)
        self.assertIsNone(ok(request("GET", "/admin-api/system/social-user/get?id=1", headers=self.headers)))


if __name__ == "__main__":
    unittest.main()
