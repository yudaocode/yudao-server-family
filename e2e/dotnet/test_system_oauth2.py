"""（自 e2e/go/test_system_oauth2.py 移植。列表字段含 null 成员时按 dotnet/AGENTS.md 第 13 节的 .NET 约定以系统异常拒绝、
不写库，Java 与 Go 照存 null 成员；其余断言不变。）

System OAuth2 管理端的 HTTP E2E（主实例）：OAuth2 客户端的增删改查与校验，访问令牌的分页与强制退出。

用例只建自己的客户端，不改种子里的 default 客户端（登录依赖它）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：OAuth2ClientServiceImpl（client_id 唯一，更新只写非 null 字段，
批量删除不校验存在）、OAuth2ClientSaveReqVO（校验文案，additionalInformation 为空或 JSONUtil.isTypeJSON）、
OAuth2TokenController（delete、delete-list 经 AdminAuthService#logout，登录日志 LOGOUT_DELETE 202）、
OAuth2AccessTokenMapper#selectPage（user_id、user_type 精确，client_id 模糊，只列未过期，按 id 倒序）。
"""

import unittest

from e2e_support import create_admin, create_tenant, request, root_admin, run_sql
from test_auth_login import PERMISSION_INFO, UNAUTHORIZED, bearer, login_logs, tenant_headers
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, api, error, granted_user, invalid, login_token, ok, tag

CLIENT_NOT_EXISTS = error(1_002_020_000, "OAuth2 客户端不存在")
CLIENT_EXISTS = error(1_002_020_001, "OAuth2 客户端编号已存在")


def client_body(**overrides):
    return {"clientId": "e2e-" + tag(), "secret": "s-" + tag(), "name": "e2e 客户端", "logo": "https://a.example.com/l.png",
            "description": "说明", "status": 0, "accessTokenValiditySeconds": 1800, "refreshTokenValiditySeconds": 43200,
            "redirectUris": ["https://a.example.com/cb"], "authorizedGrantTypes": ["password", "refresh_token"],
            "scopes": ["user.read"], "autoApproveScopes": [], "authorities": None, "resourceIds": None,
            "additionalInformation": '{"a":1}', **overrides}


def create(body):
    result = api("POST", "/system/oauth2-client/create", body)
    assert result["code"] == 0, result
    return result["data"]


class OAuth2ClientTest(unittest.TestCase):
    maxDiff = None

    def test_validation(self):
        for overrides, message in [
            ({"clientId": None}, "客户端编号不能为空"),
            ({"logo": "not a url"}, "应用图标的地址不正确"),
            ({"redirectUris": None}, "可重定向的 URI 地址不能为空"),
            ({"redirectUris": [""]}, "重定向的 URI 不能为空"),
            ({"redirectUris": ["x"]}, "重定向的 URI 格式不正确"),
            ({"authorizedGrantTypes": None}, "授权类型不能为空"),
            ({"accessTokenValiditySeconds": None}, "访问令牌的有效期不能为空"),
            ({"additionalInformation": "abc"}, "附加信息必须是 JSON 格式"),
            ({"additionalInformation": " {x "}, "附加信息必须是 JSON 格式"),
        ]:
            self.assertEqual(api("POST", "/system/oauth2-client/create", client_body(**overrides)), invalid(message),
                             overrides)
        # 空串与 hutool isTypeJSON（去空白后首尾为 {} 或 []，不解析内容）通过
        for value in ["", " [x] ", "{not json}"]:
            self.assertEqual(api("POST", "/system/oauth2-client/create", client_body(additionalInformation=value))["code"],
                             0, value)

    def test_crud_unique_lists_and_permission(self):
        # .NET：请求体的集合字段含 null 成员按系统异常拒绝（dotnet/AGENTS.md 第 13 节），不写库
        rejected = client_body(scopes=["a", None, "b"])
        self.assertEqual(api("POST", "/system/oauth2-client/create", rejected), SYSTEM_ERROR)
        self.assertEqual(run_sql("SELECT COUNT(*) FROM system_oauth2_client WHERE client_id = '" + rejected["clientId"] + "';"),
                         [["0"]])
        body = client_body(scopes=["a", "b"], authorities=[])
        client_id = create(body)
        got = api("GET", "/system/oauth2-client/get", query={"id": client_id})["data"]
        self.assertEqual({k: v for k, v in got.items() if k != "createTime"}, {"id": client_id, **body})
        row = run_sql(f"SELECT scopes, authorities, resource_ids IS NULL FROM system_oauth2_client WHERE id = {client_id};")
        self.assertEqual(row, [['["a","b"]', "[]", "1"]])
        self.assertEqual(api("POST", "/system/oauth2-client/create", client_body(clientId=body["clientId"])),
                         CLIENT_EXISTS)
        self.assertEqual(api("POST", "/system/oauth2-client/create", client_body(clientId="default")), CLIENT_EXISTS)
        # 更新：null 字段不改，id 不存在报不存在，改成别人的 client_id 报已存在
        self.assertEqual(api("PUT", "/system/oauth2-client/update", client_body(id=999999999)), CLIENT_NOT_EXISTS)
        self.assertEqual(api("PUT", "/system/oauth2-client/update", client_body()), CLIENT_NOT_EXISTS)
        self.assertEqual(api("PUT", "/system/oauth2-client/update", client_body(id=client_id, clientId="default")),
                         CLIENT_EXISTS)
        update = client_body(id=client_id, clientId=body["clientId"], name="改名", description=None, scopes=None,
                             status=1)
        self.assertEqual(api("PUT", "/system/oauth2-client/update", update), ok(True))
        got = api("GET", "/system/oauth2-client/get", query={"id": client_id})["data"]
        self.assertEqual((got["name"], got["description"], got["scopes"], got["status"]),
                         ("改名", "说明", ["a", "b"], 1))
        page = api("GET", "/system/oauth2-client/page", query={"pageNo": 1, "pageSize": 10, "name": "改名",
                                                               "status": 1})["data"]
        self.assertIn(client_id, [item["id"] for item in page["list"]])
        # 历史数据里的列表列按 JacksonTypeHandler 读取
        run_sql(f"UPDATE system_oauth2_client SET authorities = '[1,true,null,\"x\"]' WHERE id = {client_id};")
        got = api("GET", "/system/oauth2-client/get", query={"id": client_id})["data"]
        self.assertEqual(got["authorities"], ["1", "true", None, "x"])
        # 权限
        _, _, username, password = granted_user(root_admin()["tenant_id"], ["system:oauth2-client:query"])
        reader = login_token(root_admin()["tenant_id"], username, password)
        self.assertEqual(api("GET", "/system/oauth2-client/get", query={"id": client_id}, token=reader)["code"], 0)
        self.assertEqual(api("GET", "/system/oauth2-client/page", query={"pageNo": 1, "pageSize": 1}, token=reader)["code"],
                         0)
        self.assertEqual(api("POST", "/system/oauth2-client/create", client_body(), token=reader), FORBIDDEN)
        self.assertEqual(api("PUT", "/system/oauth2-client/update", client_body(id=client_id), token=reader), FORBIDDEN)
        self.assertEqual(api("DELETE", "/system/oauth2-client/delete", query={"id": client_id}, token=reader), FORBIDDEN)
        self.assertEqual(api("DELETE", "/system/oauth2-client/delete-list", query={"ids": client_id}, token=reader),
                         FORBIDDEN)
        _, _, username, password = granted_user(root_admin()["tenant_id"], ["system:oauth2-client:create"])
        writer = login_token(root_admin()["tenant_id"], username, password)
        self.assertEqual(api("GET", "/system/oauth2-client/get", query={"id": client_id}, token=writer), FORBIDDEN)
        self.assertEqual(api("GET", "/system/oauth2-client/page", query={"pageNo": 1, "pageSize": 1}, token=writer),
                         FORBIDDEN)
        self.assertEqual(request("GET", f"/admin-api/system/oauth2-client/get?id={client_id}", headers=tenant_headers()),
                         UNAUTHORIZED)
        # 删除：单删校验存在、写删除人，批量删除不校验
        self.assertEqual(api("DELETE", "/system/oauth2-client/delete", query={"id": 999999999}), CLIENT_NOT_EXISTS)
        self.assertEqual(api("DELETE", "/system/oauth2-client/delete", query={"id": client_id}), ok(True))
        self.assertEqual(run_sql(f"SELECT deleted + 0, updater FROM system_oauth2_client WHERE id = {client_id};"),
                         [["1", str(root_admin()["user_id"])]])
        self.assertEqual(api("GET", "/system/oauth2-client/get", query={"id": client_id}), ok(None))
        other = create(client_body())
        self.assertEqual(api("DELETE", "/system/oauth2-client/delete-list", query={"ids": f"{other},999999999"}),
                         ok(True))
        self.assertEqual(api("GET", "/system/oauth2-client/get", query={"id": other}), ok(None))


class OAuth2TokenTest(unittest.TestCase):
    maxDiff = None

    def test_page_and_force_logout(self):
        suffix = tag()
        tenant_id = create_tenant("e2e-oauth2-" + suffix)
        username, password = "e2eo" + suffix, "Pw" + tag() + tag()
        user_id = create_admin(tenant_id, username, password)
        first = login_token(tenant_id, username, password)
        second = login_token(tenant_id, username, password)
        admin = login_token(tenant_id, username, password)
        page = api("GET", "/system/oauth2-token/page", token=admin, tenant_id=tenant_id,
                   query={"pageNo": 1, "pageSize": 10, "userId": user_id, "userType": 2, "clientId": "defa"})["data"]
        self.assertEqual(page["total"], 3)
        self.assertEqual([item["accessToken"] for item in page["list"]], [admin, second, first])
        item = page["list"][0]
        self.assertEqual(sorted(item), sorted(["id", "accessToken", "refreshToken", "userId", "userType", "clientId",
                                               "createTime", "expiresTime"]))
        self.assertEqual((item["userId"], item["userType"], item["clientId"]), (user_id, 2, "default"))
        # 过期的令牌不列出；其它租户看不到
        run_sql(f"UPDATE system_oauth2_access_token SET expires_time = NOW() - INTERVAL 1 MINUTE "
                f"WHERE access_token = '{first}';")
        page = api("GET", "/system/oauth2-token/page", token=admin, tenant_id=tenant_id,
                   query={"pageNo": 1, "pageSize": 10, "userId": user_id})["data"]
        self.assertEqual(page["total"], 2)
        root_page = api("GET", "/system/oauth2-token/page", query={"pageNo": 1, "pageSize": 10, "userId": user_id})
        self.assertEqual(root_page["data"]["total"], 0)
        # 强制退出：令牌失效，登录日志 202（不更新最后登录信息）
        before = run_sql(f"SELECT login_date FROM system_users WHERE id = {user_id};")
        self.assertEqual(api("DELETE", "/system/oauth2-token/delete", token=admin, tenant_id=tenant_id,
                             query={"accessToken": second}), ok(True))
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(second, tenant_id)), UNAUTHORIZED)
        self.assertEqual(login_logs(tenant_id, username)[0], ["202", "0"])
        self.assertEqual(run_sql(f"SELECT login_date FROM system_users WHERE id = {user_id};"), before)
        # 不存在的令牌照常成功；批量删除逗号分隔，逐个登出
        third = login_token(tenant_id, username, password)
        fourth = login_token(tenant_id, username, password)
        self.assertEqual(api("DELETE", "/system/oauth2-token/delete", token=admin, tenant_id=tenant_id,
                             query={"accessToken": "nope"}), ok(True))
        self.assertEqual(api("DELETE", "/system/oauth2-token/delete-list", token=admin, tenant_id=tenant_id,
                             query={"accessTokens": f"{third}, {fourth}"}), ok(True))
        for token in (third, fourth):
            self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(token, tenant_id)), UNAUTHORIZED)
        self.assertEqual([row[0] for row in login_logs(tenant_id, username)[:2]], ["202", "202"])
        self.assertEqual(api("DELETE", "/system/oauth2-token/delete-list", token=admin, tenant_id=tenant_id),
                         error(400, "请求参数缺失:accessTokens"))
        # 别的租户的令牌在本租户删除不生效
        self.assertEqual(api("DELETE", "/system/oauth2-token/delete", query={"accessToken": admin}), ok(True))
        self.assertEqual(request("GET", PERMISSION_INFO, headers=bearer(admin, tenant_id))["code"], 0)
        # 权限
        _, _, plain_user, plain_password = granted_user(tenant_id, ["system:oauth2-token:page"])
        reader = login_token(tenant_id, plain_user, plain_password)
        self.assertEqual(api("GET", "/system/oauth2-token/page", token=reader, tenant_id=tenant_id,
                             query={"pageNo": 1, "pageSize": 10})["code"], 0)
        self.assertEqual(api("DELETE", "/system/oauth2-token/delete", token=reader, tenant_id=tenant_id,
                             query={"accessToken": admin}), FORBIDDEN)
