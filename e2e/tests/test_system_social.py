"""System 社交登录的 HTTP E2E（主实例）：社交客户端的增删改查与校验，授权跳转地址、社交快捷登录、账号密码登录并绑定、
个人中心绑定与解绑，以及社交用户的管理查询。

社交平台是 run.sh 启动的本机替身（social_fake.py，只实现钉钉新版的换码与取用户），服务经测试开关
YUDAO_SOCIAL_API_BASE_OVERRIDE 把平台请求改发到替身；不访问真实平台。其它平台的请求构造与响应解析由
各端社交客户端单元测试覆盖。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：SocialClientServiceImpl（同租户 socialType + userType 唯一，
getAuthorizeUrl 只用启用的客户端）、SocialUserServiceImpl（authSocialUser 按 type + openid 更新或插入，bindSocialUser 先删旧绑定，
unbindSocialUser 删本人在该平台的绑定）、AdminAuthServiceImpl（socialLogin 未绑定报 1_002_000_005，账号密码登录带社交参数时
密码通过后绑定，登录日志 101）。与 Java 的差异（不保存令牌、授权码与 state，state 一次性且绑定租户与客户端，
未绑定时的接续记录）见各端的社交登录约定。
"""

import json
import os
import unittest
import urllib.parse

from e2e_support import create_admin, create_tenant, request, run_sql
from test_auth_login import LOGIN, UNAUTHORIZED, bearer, login_body, login_logs, tenant_headers
from test_system_admin import FORBIDDEN, api, error, granted_user, invalid, login_token, ok, tag

DINGTALK = 20
ADMIN = 2
NOT_BIND = error(1_002_000_005, "未绑定账号，需要进行绑定")
SOCIAL_USER_NOT_FOUND = error(1_002_018_001, "社交授权失败，找不到对应的用户")
CLIENT_NOT_EXISTS = error(1_002_018_210, "社交客户端不存在")
CLIENT_UNIQUE = error(1_002_018_211, "社交客户端已存在配置")


def auth_failure(reason):
    return error(1_002_018_000, "社交授权失败，原因是：" + reason)


def fake(path, code):
    base = os.environ["E2E_SOCIAL_FAKE_URL"]
    return request("GET", path + "?" + urllib.parse.urlencode({"code": code}), base_url=base)


def fake_calls(code):
    return fake("/__e2e/calls", code)["calls"]


def client_body(**overrides):
    return {"name": "e2e 钉钉", "socialType": DINGTALK, "userType": ADMIN, "clientId": "ding" + tag(),
            "clientSecret": "secret-" + tag(), "agentId": None, "publicKey": None, "status": 0, **overrides}


class SocialTenant:
    """独立租户：社交客户端按租户 + 平台 + 用户类型唯一，各用例不与其它模块共用。"""

    def __init__(self):
        suffix = tag()
        self.tenant_id = create_tenant("e2e-social-" + suffix)
        self.username, self.password = "e2esoc" + suffix, "Pw" + tag() + tag()
        self.user_id = create_admin(self.tenant_id, self.username, self.password)
        self.token = login_token(self.tenant_id, self.username, self.password)

    def api(self, method, path, body=None, query=None, token=None):
        return api(method, path, body, token=token or self.token, tenant_id=self.tenant_id, query=query)

    def headers(self):
        return tenant_headers(self.tenant_id)

    def create_client(self, **overrides):
        body = client_body(**overrides)
        result = self.api("POST", "/system/social-client/create", body)
        assert result["code"] == 0, result
        return result["data"], body

    def authorize(self, redirect="https://admin.example.com/social-login?a=1"):
        query = urllib.parse.urlencode({"type": DINGTALK, "redirectUri": redirect})
        result = request("GET", "/admin-api/system/auth/social-auth-redirect?" + query, headers=self.headers())
        assert result["code"] == 0, result
        url = urllib.parse.urlsplit(result["data"])
        return url, urllib.parse.parse_qs(url.query)["state"][0]

    def social_login(self, code, state, social_type=DINGTALK):
        return request("POST", "/admin-api/system/auth/social-login", headers=self.headers(),
                       body={"type": social_type, "code": code, "state": state})

    def password_login(self, code, state, password=None):
        body = {**login_body(self.username, password or self.password), "socialType": DINGTALK,
                "socialCode": code, "socialState": state}
        return request("POST", LOGIN, headers=self.headers(), body=body)

    def bind_list(self):
        return self.api("GET", "/system/social-user/get-bind-list")["data"]

    def binds(self):
        return run_sql(f"SELECT user_id, social_type FROM system_social_user_bind WHERE tenant_id = {self.tenant_id} "
                       "AND deleted = b'0' ORDER BY id;")


class SocialClientTest(unittest.TestCase):
    maxDiff = None

    def test_client_crud_validation_unique_and_permission(self):
        t = SocialTenant()
        self.assertEqual(t.api("POST", "/system/social-client/create", client_body(socialType=11)),
                         invalid("必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]"))
        self.assertEqual(t.api("POST", "/system/social-client/create", client_body(userType=3)),
                         invalid("必须在指定范围 [1, 2]"))
        self.assertEqual(t.api("POST", "/system/social-client/create", client_body(clientSecret=None)),
                         invalid("客户端密钥不能为空"))
        client_id, body = t.create_client()
        got = t.api("GET", "/system/social-client/get", query={"id": client_id})["data"]
        self.assertEqual({k: v for k, v in got.items() if k != "createTime"}, {"id": client_id, **body})
        self.assertEqual(t.api("POST", "/system/social-client/create", client_body()), CLIENT_UNIQUE)
        # 其它租户可以有同平台同用户类型的客户端
        other = SocialTenant()
        other.create_client()
        self.assertEqual(t.api("PUT", "/system/social-client/update", client_body(id=999999999)), CLIENT_NOT_EXISTS)
        update = client_body(id=client_id, name="改名", status=1)
        self.assertEqual(t.api("PUT", "/system/social-client/update", update), ok(True))
        page = t.api("GET", "/system/social-client/page", query={"pageNo": 1, "pageSize": 10, "name": "改"})["data"]
        self.assertEqual((page["total"], page["list"][0]["id"], page["list"][0]["status"]), (1, client_id, 1))
        _, _, username, password = granted_user(t.tenant_id, ["system:social-client:query"])
        reader = login_token(t.tenant_id, username, password)
        self.assertEqual(t.api("GET", "/system/social-client/get", query={"id": client_id}, token=reader)["code"], 0)
        self.assertEqual(t.api("POST", "/system/social-client/create", client_body(), token=reader), FORBIDDEN)
        self.assertEqual(t.api("DELETE", "/system/social-client/delete", query={"id": 999999999}), CLIENT_NOT_EXISTS)
        self.assertEqual(t.api("DELETE", "/system/social-client/delete-list", query={"ids": f"{client_id},999999999"}),
                         ok(True))
        self.assertEqual(t.api("GET", "/system/social-client/get", query={"id": client_id}), ok(None))


class SocialLoginTest(unittest.TestCase):
    maxDiff = None

    def test_authorize_requires_enabled_client(self):
        t = SocialTenant()
        query = urllib.parse.urlencode({"type": DINGTALK, "redirectUri": "https://a.example.com/cb"})
        path = "/admin-api/system/auth/social-auth-redirect?"
        self.assertEqual(request("GET", path + query, headers=t.headers()), auth_failure("社交平台未配置"))
        client_id, body = t.create_client(status=1)
        self.assertEqual(request("GET", path + query, headers=t.headers()), auth_failure("社交平台未配置"))
        t.api("PUT", "/system/social-client/update", {**body, "id": client_id, "status": 0})
        url, state = t.authorize()
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "login.dingtalk.com", "/oauth2/challenge.htm"))
        params = urllib.parse.parse_qs(url.query)
        self.assertEqual((params["client_id"], params["redirect_uri"]),
                         ([body["clientId"]], ["https://admin.example.com/social-login?a=1"]))
        self.assertEqual(len(state), 32)
        self.assertEqual(request("GET", path + urllib.parse.urlencode({"type": "x", "redirectUri": "r"}),
                                 headers=t.headers())["code"], 400)

    @unittest.skipUnless(os.getenv("E2E_SOCIAL_FAKE_URL"), "需要本轮隔离的社交平台服务地址")
    def test_login_not_bound_then_password_login_binds(self):
        t = SocialTenant()
        _, body = t.create_client()
        _, state = t.authorize()
        code = f"ok-u{tag()}-1"
        self.assertEqual(t.social_login(code, state), NOT_BIND)
        self.assertEqual(fake_calls(code), 1)
        self.assertEqual(fake("/__e2e/last", code),
                         {"grantType": "authorization_code", "clientId": body["clientId"],
                          "clientSecret": body["clientSecret"], "code": code})
        # state 一次性：同一 state 再用报非法 state，不再请求平台
        self.assertEqual(t.social_login(code, state), auth_failure("Illegal state [DINGTALK_V2]"))
        self.assertEqual(fake_calls(code), 1)
        # 密码错误不消费接续记录
        self.assertEqual(t.password_login(code, state, password="wrong-pass")["code"], 1_002_000_000)
        # 账号密码登录取用接续记录绑定，不再请求平台
        logged = t.password_login(code, state)
        self.assertEqual(logged["code"], 0, logged)
        self.assertEqual(fake_calls(code), 1)
        self.assertEqual(t.binds(), [[str(t.user_id), str(DINGTALK)]])
        # 接续记录只能用一次
        again = t.password_login(code, state)
        self.assertEqual(again, auth_failure("Illegal state [DINGTALK_V2]"))
        # 已绑定后社交快捷登录成功，登录日志 101
        openid = code.split("-")[1]
        _, state = t.authorize()
        code2 = f"ok-{openid}-2"
        social = t.social_login(code2, state)
        self.assertEqual(social["code"], 0, social)
        self.assertEqual(login_logs(t.tenant_id, t.username)[0], ["101", "0"])
        info = request("GET", "/admin-api/system/auth/get-permission-info",
                       headers=bearer(social["data"]["accessToken"], t.tenant_id))
        self.assertEqual(info["data"]["user"]["id"], t.user_id)
        # 社交用户不保存令牌、授权码与 state
        row = run_sql("SELECT token IS NULL, code, state IS NULL, nickname, raw_token_info FROM system_social_user "
                      f"WHERE tenant_id = {t.tenant_id} AND openid = '{openid}' AND deleted = b'0';")
        self.assertEqual(row[0][:4], ["1", "", "1", "钉钉用户" + openid])
        self.assertNotIn("at-" + code2, row[0][4])
        self.assertNotIn("rt-" + code2, row[0][4])

    @unittest.skipUnless(os.getenv("E2E_SOCIAL_FAKE_URL"), "需要本轮隔离的社交平台服务地址")
    def test_platform_error_and_param_length(self):
        t = SocialTenant()
        t.create_client()
        _, state = t.authorize()
        code = "err-" + tag()
        result = t.social_login(code, state)
        self.assertEqual(result, auth_failure("社交平台返回错误（错误码 invalidAuthCode） [DINGTALK_V2]"))
        self.assertNotIn("内部文案", json.dumps(result, ensure_ascii=False))
        self.assertEqual(t.social_login("x" * 257, state), invalid("授权码长度不能超过 256 个字符"))
        self.assertEqual(t.social_login("", state), invalid("授权码不能为空"))
        self.assertEqual(t.social_login("ok-a-1", state, social_type=21),
                         invalid("必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]"))
        # 别的租户签发的 state 在本租户不通过，也不被消费
        other = SocialTenant()
        other.create_client()
        _, other_state = other.authorize()
        self.assertEqual(t.social_login("ok-b-1", other_state), auth_failure("Illegal state [DINGTALK_V2]"))
        self.assertEqual(other.social_login(f"ok-u{tag()}-1", other_state), NOT_BIND)

    @unittest.skipUnless(os.getenv("E2E_SOCIAL_FAKE_URL"), "需要本轮隔离的社交平台服务地址")
    def test_profile_bind_unbind_and_admin_query(self):
        t = SocialTenant()
        t.create_client()
        self.assertEqual(t.bind_list(), [])
        openid = "u" + tag()
        _, state = t.authorize()
        self.assertEqual(t.api("POST", "/system/social-user/bind",
                               {"type": DINGTALK, "code": f"ok-{openid}-1", "state": state}), ok(True))
        bound = t.bind_list()
        self.assertEqual([(item["type"], item["openid"], item["nickname"]) for item in bound],
                         [(DINGTALK, openid, "钉钉用户" + openid)])
        social_user_id = bound[0]["id"]
        got = t.api("GET", "/system/social-user/get", query={"id": social_user_id})["data"]
        self.assertEqual((got["token"], got["code"], got["state"]), (None, None, None))
        self.assertNotIn("accessToken", got["rawTokenInfo"] or "")
        self.assertEqual(json.loads(got["rawUserInfo"])["unionId"], openid)
        page = t.api("GET", "/system/social-user/page", query={"pageNo": 1, "pageSize": 10, "openid": openid})["data"]
        self.assertEqual([item["id"] for item in page["list"]], [social_user_id])
        # 换绑：同平台的新社交用户替换旧绑定
        other_openid = "u" + tag()
        _, state = t.authorize()
        t.api("POST", "/system/social-user/bind", {"type": DINGTALK, "code": f"ok-{other_openid}-1", "state": state})
        self.assertEqual([item["openid"] for item in t.bind_list()], [other_openid])
        self.assertEqual(t.api("DELETE", "/system/social-user/unbind", {"type": DINGTALK, "openid": "nobody"}),
                         SOCIAL_USER_NOT_FOUND)
        self.assertEqual(t.api("DELETE", "/system/social-user/unbind", {"type": DINGTALK, "openid": other_openid}),
                         ok(True))
        self.assertEqual(t.bind_list(), [])
        _, _, username, password = granted_user(t.tenant_id, [])
        plain = login_token(t.tenant_id, username, password)
        self.assertEqual(t.api("GET", "/system/social-user/page", query={"pageNo": 1, "pageSize": 10}, token=plain),
                         FORBIDDEN)
        self.assertEqual(t.api("GET", "/system/social-user/get-bind-list", token=plain), ok([]))
        self.assertEqual(request("GET", "/admin-api/system/social-user/get-bind-list", headers=t.headers()),
                         UNAUTHORIZED)
