"""OAuth2 管理端，经真实 HTTP。

断言来源（Java 基线 9be291b8）：OAuth2ClientController/OAuth2ClientServiceImpl、OAuth2TokenController、
AdminAuthServiceImpl#logout(token, LOGOUT_DELETE)。
日志及凭据契约：强制退出别的租户的令牌不记日志、不清缓存（Java 仍记 202 日志）；批量强制退出的 accessTokens 不进访问日志。
同 Java：参数绑定与校验（400）先于权限码（403）；删除接口也收表单请求体（FormContentFilter，查询串的值在前）；
202 日志的创建人是当前管理员。凭据只用合成占位值。
OAuth2 开放接口（/system/oauth2/*）不在首版。
"""

import json
import secrets
import time
import unittest
import urllib.parse
import urllib.request

from e2e_support import create_admin, create_tenant, env, is_postgres, is_sqlserver, redis_get, request, run_sql, sql_string
from test_auth_login import bearer, login, tenant_headers
from support.workflow_fixtures import ok

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
PLACEHOLDER = "fixture-credential-placeholder"


def headers_of(tenant_id, username, password):
    return bearer(ok(login(username, password, headers=tenant_headers(tenant_id)))["accessToken"], tenant_id)


def delete_form(path, headers, form):
    """DELETE 带 application/x-www-form-urlencoded 请求体，返回 JSON 响应体。"""
    data = urllib.parse.urlencode(form).encode("ascii")
    req = urllib.request.Request(env("E2E_BASE_URL") + path, data=data, method="DELETE",
                                 headers=dict(headers, **{"Content-Type": "application/x-www-form-urlencoded"}))
    with _OPENER.open(req, timeout=15) as response:
        assert response.status == 200, response.status
        return json.loads(response.read().decode("utf-8"))


def json_with_literal(body, marker, literal):
    """把 body 序列化后，用原文 literal 替换值为 marker 的字符串（含引号），返回 bytes。"""
    text = json.dumps(body)
    quoted = json.dumps(marker)
    assert text.count(quoted) == 1, text
    return text.replace(quoted, literal).encode("utf-8")


def access_log_params(marker, at_least):
    """访问日志异步写入：等到请求参数含 marker 的记录不少于 at_least 条。"""
    rows = []
    for _ in range(50):
        rows = run_sql("SELECT request_params FROM infra_api_access_log WHERE request_params LIKE "
                       f"{sql_string('%' + marker + '%')};")
        if len(rows) >= at_least:
            break
        time.sleep(0.1)
    return [row[0] for row in rows]


class OAuth2AdminTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        suffix = secrets.token_hex(3)
        cls.suffix = suffix
        cls.tenant = create_tenant("e2e-o2-" + suffix)
        cls.password = "Pw-" + secrets.token_hex(6)
        cls.admin_name = "e2eo2a" + suffix
        cls.victim_name = "e2eo2v" + suffix
        cls.admin = create_admin(cls.tenant, cls.admin_name, cls.password)
        cls.victim = create_admin(cls.tenant, cls.victim_name, cls.password)
        cls.headers = headers_of(cls.tenant, cls.admin_name, cls.password)
        # 缓存与表单用例另用一个被退出的用户，不影响按受害用户核对的 202 日志条数
        cls.target_name = "e2eo2t" + suffix
        create_admin(cls.tenant, cls.target_name, cls.password)
        # 无权限用户：去掉超级管理员角色
        cls.plain_name = "e2eo2p" + suffix
        plain = create_admin(cls.tenant, cls.plain_name, cls.password)
        run_sql(f"DELETE FROM system_user_role WHERE user_id = {plain} AND tenant_id = {cls.tenant};")

    def test_client_crud(self):
        client_id = "e2e-o2-" + self.suffix
        body = {"clientId": client_id, "secret": "e2e-secret", "name": client_id, "logo": "https://example.com/a.png",
                "status": 0, "accessTokenValiditySeconds": 1800, "refreshTokenValiditySeconds": 43200,
                "redirectUris": ["https://example.com/cb"], "authorizedGrantTypes": ["password"],
                "scopes": ["user.read", None], "additionalInformation": "{}"}
        bad = dict(body, redirectUris=["not-a-url"])
        result = request("POST", "/admin-api/system/oauth2-client/create", headers=self.headers, body=bad)
        self.assertEqual(result["msg"], "请求参数不正确:重定向的 URI 格式不正确", result)
        created = int(ok(request("POST", "/admin-api/system/oauth2-client/create", headers=self.headers, body=body)))
        again = request("POST", "/admin-api/system/oauth2-client/create", headers=self.headers, body=body)
        self.assertEqual((again["code"], again["msg"]), (1_002_020_001, "OAuth2 客户端编号已存在"))
        got = ok(request("GET", f"/admin-api/system/oauth2-client/get?id={created}", headers=self.headers))
        self.assertEqual((got["clientId"], got["secret"], got["scopes"]), (client_id, "e2e-secret", ["user.read", None]))
        self.assertEqual(run_sql(f"SELECT scopes FROM system_oauth2_client WHERE id = {created};"),
                         [['["user.read",null]']])
        update = {"id": created, "clientId": client_id, "name": client_id + "-改", "secret": "s2",
                  "logo": "https://example.com/b.png", "status": 1, "accessTokenValiditySeconds": 60,
                  "refreshTokenValiditySeconds": 120, "redirectUris": [], "authorizedGrantTypes": []}
        ok(request("PUT", "/admin-api/system/oauth2-client/update", headers=self.headers, body=update))
        page = ok(request("GET", "/admin-api/system/oauth2-client/page?status=1&name="
                          + urllib.parse.quote(client_id), headers=self.headers))
        self.assertEqual([(int(item["id"]), item["scopes"]) for item in page["list"]], [(created, ["user.read", None])])
        ok(request("DELETE", f"/admin-api/system/oauth2-client/delete?id={created}", headers=self.headers))
        missing = request("DELETE", f"/admin-api/system/oauth2-client/delete?id={created}", headers=self.headers)
        self.assertEqual(missing["code"], 1_002_020_000, missing)
        ok(request("DELETE", f"/admin-api/system/oauth2-client/delete-list?ids={created}", headers=self.headers))

    def test_client_status_range_and_json_binding(self):
        """状态按当前库的列范围（MySQL tinyint、PostgreSQL/SQL Server smallint），数值与列表按 Jackson 2.21.4 绑定（JDK 17 实测）。"""
        client_id = "e2e-o2b-" + self.suffix
        body = {"clientId": client_id, "secret": "e2e-secret", "name": client_id, "logo": "https://example.com/a.png",
                "status": 0, "accessTokenValiditySeconds": 1800, "refreshTokenValiditySeconds": 43200,
                "redirectUris": ["https://example.com/cb"], "authorizedGrantTypes": ["password"]}
        rows = f"SELECT COUNT(*) FROM system_oauth2_client WHERE client_id = {sql_string(client_id)};"
        for key, value, expected in [
            ("redirectUris", "", (400, "请求参数类型错误:")),
            ("redirectUris", "https://example.com/cb", (400, "请求参数类型错误:redirectUris")),
            ("accessTokenValiditySeconds", "1800.0", (400, "请求参数类型错误:1800.0")),
            ("accessTokenValiditySeconds", 2_147_483_648, (500, "系统异常")),
            ("status", 40_000, (500, "系统异常")),
            # 文本 null 只认去空白后的小写 null；文本数字按 Integer.parseInt（收 Unicode 数字，仍要在范围内）
            ("status", "NULL", (400, "请求参数类型错误:NULL")),
            ("status", " null ", (400, "请求参数不正确:状态不能为空")),
            ("accessTokenValiditySeconds", "２１４７４８３６４８", (400, "请求参数类型错误:２１４７４８３６４８")),
        ]:
            result = request("POST", "/admin-api/system/oauth2-client/create", headers=self.headers,
                             body=dict(body, **{key: value}))
            self.assertEqual((result["code"], result["msg"]), expected, (key, value))
            self.assertEqual(run_sql(rows), [["0"]], (key, value))
        created = int(ok(request("POST", "/admin-api/system/oauth2-client/create", headers=self.headers,
                                 body=dict(body, accessTokenValiditySeconds=1800.5, status=1.0))))
        self.assertEqual(run_sql(f"SELECT access_token_validity_seconds, status FROM system_oauth2_client "
                                 f"WHERE id = {created};"), [["1800", "1"]])
        result = request("PUT", "/admin-api/system/oauth2-client/update", headers=self.headers,
                         body=dict(body, id=created, status=200))
        if is_postgres() or is_sqlserver():
            ok(result)
            status = "200"
        else:
            self.assertEqual((result["code"], result["msg"]), (500, "系统异常"))
            status = "1"
        self.assertEqual(run_sql(f"SELECT status FROM system_oauth2_client WHERE id = {created};"), [[status]])
        # 编号小于 Long 下限：整数字面量越界报错；同值的浮点字面量舍入成 Long.MIN_VALUE，按不存在处理。
        # 请求体按原文发送（json.dumps 会把浮点写成 -9.223372036854776e+18）
        for literal, expected in [("-9223372036854775809", (500, "系统异常")),
                                  ("-9223372036854775809.0", (1_002_020_000, "OAuth2 客户端不存在")),
                                  ("-92233720368547758090e-1", (1_002_020_000, "OAuth2 客户端不存在"))]:
            result = request("PUT", "/admin-api/system/oauth2-client/update", headers={**self.headers, "Content-Type": "application/json"},
                             data=json_with_literal(dict(body, id="@id"), "@id", literal))
            self.assertEqual((result["code"], result["msg"]), expected, literal)
        ok(request("PUT", "/admin-api/system/oauth2-client/update", headers=self.headers,
                   body=dict(body, id=str(created), accessTokenValiditySeconds="１８００",
                             refreshTokenValiditySeconds=" ٦٠٠ ", status=0)))
        self.assertEqual(run_sql(f"SELECT access_token_validity_seconds, refresh_token_validity_seconds "
                                 f"FROM system_oauth2_client WHERE id = {created};"), [["1800", "600"]])
        run_sql(f"DELETE FROM system_oauth2_client WHERE id = {created};")

    def test_client_json_duplicate_keys_and_order(self):
        """请求体原文：重复的键逐次绑定、错误按出现先后、数字原文与长度上限、根值后的内容不读
        （Jackson 2.21.4 实测）。"""
        client_id = "e2e-o2d-" + self.suffix
        head = (f'{{"clientId":{json.dumps(client_id)},"secret":"e2e-secret","logo":"https://example.com/a.png",'
                f'"redirectUris":["https://example.com/cb"],"authorizedGrantTypes":["password"],'
                f'"refreshTokenValiditySeconds":43200')
        rows = f"SELECT COUNT(*) FROM system_oauth2_client WHERE client_id = {sql_string(client_id)};"
        digits = "1" * 1001
        for tail, expected in [
            # 先出现的那次绑定失败，最后一次能绑定也报错；最后一次失败同样报错
            ('"name":"n","status":"x","accessTokenValiditySeconds":1800,"status":0}', (400, "请求参数类型错误:x")),
            ('"name":"n","status":0,"accessTokenValiditySeconds":1800,"status":"y"}', (400, "请求参数类型错误:y")),
            # 普通字段（name）需要转换时也一样
            ('"name":12,"accessTokenValiditySeconds":"z","accessTokenValiditySeconds":1800,"status":0}',
             (400, "请求参数类型错误:z")),
            # 多个错误报请求体里先出现的
            ('"name":"n","status":"b","accessTokenValiditySeconds":"a"}', (400, "请求参数类型错误:b")),
            ('"name":"n","accessTokenValiditySeconds":"a","status":"b"}', (400, "请求参数类型错误:a")),
            # 数字长度超过 1000（未知字段同样）报系统异常；先出现的绑定错误优先
            (f'"name":"n","status":0,"accessTokenValiditySeconds":1800,"other":{digits}}}', (500, "系统异常")),
            (f'"name":"n","status":"c","other":{digits},"accessTokenValiditySeconds":1800}}',
             (400, "请求参数类型错误:c")),
        ]:
            result = request("POST", "/admin-api/system/oauth2-client/create", headers={**self.headers, "Content-Type": "application/json"},
                             data=(head + "," + tail).encode("utf-8"))
            self.assertEqual((result["code"], result["msg"]), expected, tail[:80])
            self.assertEqual(run_sql(rows), [["0"]], tail[:80])
        # 数字转成字符串字段时取原文；根值之后的内容不读
        created = int(ok(request(
            "POST", "/admin-api/system/oauth2-client/create", headers={**self.headers, "Content-Type": "application/json"},
            data=(head + ',"name":-9223372036854775809.50,"status":"1","status":0,"accessTokenValiditySeconds":1800}'
                  ' 这之后不读 {').encode("utf-8"))))
        self.assertEqual(run_sql(f"SELECT name, status FROM system_oauth2_client WHERE id = {created};"),
                         [["-9223372036854775809.50", "0"]])
        run_sql(f"DELETE FROM system_oauth2_client WHERE id = {created};")

    def test_token_page_and_force_logout(self):
        victim = ok(login(self.victim_name, self.password, headers=tenant_headers(self.tenant)))["accessToken"]
        login_date = run_sql(f"SELECT login_date FROM system_users WHERE id = {self.victim};")
        page = ok(request("GET", f"/admin-api/system/oauth2-token/page?userId={self.victim}&clientId=default",
                          headers=self.headers))
        self.assertIn(victim, [item["accessToken"] for item in page["list"]])
        ok(request("DELETE", "/admin-api/system/oauth2-token/delete?accessToken=" + victim, headers=self.headers))
        denied = request("GET", "/admin-api/system/auth/get-permission-info", headers=bearer(victim, self.tenant))
        self.assertEqual(denied["code"], 401, denied)
        logs = run_sql(f"SELECT log_type, result, user_type, creator, updater FROM system_login_log "
                       f"WHERE tenant_id = {self.tenant} AND username = {sql_string(self.victim_name)} AND log_type = 202;")
        admin = str(self.admin)
        self.assertEqual(logs, [["202", "0", "2", admin, admin]])
        self.assertEqual(run_sql(f"SELECT updater FROM system_oauth2_access_token "
                                 f"WHERE access_token = {sql_string(victim)};"), [[admin]])
        self.assertEqual(run_sql(f"SELECT login_date FROM system_users WHERE id = {self.victim};"), login_date)
        # 不存在的令牌与批量：照常成功
        ok(request("DELETE", "/admin-api/system/oauth2-token/delete?accessToken=missing", headers=self.headers))
        ok(request("DELETE", "/admin-api/system/oauth2-token/delete-list?accessTokens=a,b", headers=self.headers))

    def test_forced_logout_removes_only_target_cache(self):
        """同租户强制退出只删目标的 Redis 缓存，操作员的缓存与会话不受影响。"""
        operator = ok(login(self.admin_name, self.password, headers=tenant_headers(self.tenant)))["accessToken"]
        target = ok(login(self.target_name, self.password, headers=tenant_headers(self.tenant)))["accessToken"]
        key, operator_key = "oauth2_access_token:" + target, "oauth2_access_token:" + operator
        self.assertIsNotNone(redis_get(key))
        self.assertIsNotNone(redis_get(operator_key))
        query = urllib.parse.urlencode({"accessToken": target})
        ok(request("DELETE", "/admin-api/system/oauth2-token/delete?" + query, headers=bearer(operator, self.tenant)))
        self.assertIsNone(redis_get(key))
        self.assertIsNotNone(redis_get(operator_key))
        denied = request("GET", "/admin-api/system/auth/get-permission-info", headers=bearer(target, self.tenant))
        self.assertEqual(denied["code"], 401, denied)
        ok(request("GET", "/admin-api/system/auth/get-permission-info", headers=bearer(operator, self.tenant)))

    def test_parameters_are_checked_before_permission(self):
        plain = headers_of(self.tenant, self.plain_name, self.password)
        for path, msg in [("/admin-api/system/oauth2-client/delete", "请求参数缺失:id"),
                          ("/admin-api/system/oauth2-token/delete", "请求参数缺失:accessToken"),
                          ("/admin-api/system/oauth2-token/delete-list", "请求参数缺失:accessTokens")]:
            result = request("DELETE", path, headers=plain)
            self.assertEqual((result["code"], result["msg"]), (400, msg), path)
        result = request("POST", "/admin-api/system/oauth2-client/create", headers=plain, body={"secret": "x"})
        self.assertEqual(result["code"], 400, result)
        result = request("GET", "/admin-api/system/oauth2-token/page?pageSize=201", headers=plain)
        self.assertEqual(result["code"], 400, result)
        for method, path in [("DELETE", "/admin-api/system/oauth2-client/delete?id=1"),
                             ("DELETE", "/admin-api/system/oauth2-token/delete-list?accessTokens=missing"),
                             ("GET", "/admin-api/system/oauth2-token/page")]:
            result = request(method, path, headers=plain)
            self.assertEqual((result["code"], result["msg"]), (403, "没有该操作权限"), path)

    def test_form_body_delete_and_access_log(self):
        marker = "e2e-o2-mark-" + self.suffix + secrets.token_hex(3)
        first = ok(login(self.target_name, self.password, headers=tenant_headers(self.tenant)))["accessToken"]
        second = ok(login(self.target_name, self.password, headers=tenant_headers(self.tenant)))["accessToken"]
        ok(delete_form("/admin-api/system/oauth2-token/delete", self.headers,
                       {"accessToken": first, "marker": marker}))
        ok(delete_form("/admin-api/system/oauth2-token/delete-list", self.headers,
                       {"accessTokens": second, "marker": marker}))
        for token in (first, second):
            denied = request("GET", "/admin-api/system/auth/get-permission-info", headers=bearer(token, self.tenant))
            self.assertEqual(denied["code"], 401, denied)
        logged = access_log_params(marker, 2)
        self.assertGreaterEqual(len(logged), 2, logged)
        for params in logged:
            self.assertNotIn(first, params)
            self.assertNotIn(second, params)
        # 认证层提前拒绝（无效令牌）的请求：查询串里的凭据也不进访问日志
        rejected = marker + "-401"
        query = urllib.parse.urlencode({"accessTokens": PLACEHOLDER + "-query", "marker": rejected})
        result = delete_form("/admin-api/system/oauth2-token/delete-list?" + query,
                             bearer("fixture-invalid-placeholder", self.tenant),
                             {"accessTokens": PLACEHOLDER + "-form"})
        self.assertEqual(result["code"], 401, result)
        logged = access_log_params(rejected, 1)
        self.assertEqual(len(logged), 1, logged)
        self.assertNotIn(PLACEHOLDER, logged[0])
        run_sql(f"DELETE FROM infra_api_access_log WHERE request_params LIKE {sql_string('%' + marker + '%')};")


if __name__ == "__main__":
    unittest.main()
