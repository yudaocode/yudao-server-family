"""登录日志查询：LoginLogController#getLoginLog、getLoginLogPage（导出 Excel 未实现）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- 两个接口都要 system:login-log:query；分页参数是 `@Valid LoginLogPageReqVO`，参数错误先于权限报 400
- LoginLogMapper#selectPage：userIp、username likeIfPresent，createTime betweenIfPresent；status 为 true 只取
  result = 0（LoginResultEnum.SUCCESS），false 只取 result > 0，不传不限；按 id 倒序
- getLoginLog 是 selectById 后 BeanUtils.toBean：不存在为 null；system_login_log 带租户、逻辑删除
- LoginLogRespVO 字段顺序：id、logType、userId、userType、traceId、username、result、userIp、userAgent、createTime
"""

import unittest

from e2e_support import create_tenant, root_admin, run_sql, sql_string
from test_auth_login import login, tenant_headers
from test_system_admin import FORBIDDEN, api, granted_user, invalid, login_token, ok, tag

KEYS = ["id", "logType", "userId", "userType", "traceId", "username", "result", "userIp", "userAgent", "createTime"]


def page(token, tenant_id, **query):
    return api("GET", "/system/login-log/page", token=token, tenant_id=tenant_id,
               query={"pageNo": 1, "pageSize": 10, **query})


class LoginLogTest(unittest.TestCase):
    maxDiff = None

    def test_real_login_rows_get_and_tenant_isolation(self):
        tenant_b = create_tenant("e2e-php-loginlog-" + tag())
        user_b, _, username, password = granted_user(tenant_b, ["system:login-log:query"])
        self.assertEqual(login(username, "wrong-" + password, headers=tenant_headers(tenant_b))["code"], 1002000000)
        token = login_token(tenant_b, username, password)

        body = page(token, tenant_b, username=username)
        self.assertEqual(body["code"], 0, body)
        rows = body["data"]["list"]
        self.assertEqual([(row["logType"], row["result"]) for row in rows], [(100, 0), (100, 10)])
        self.assertEqual(body["data"]["total"], 2)
        self.assertEqual(list(rows[0]), KEYS)
        self.assertEqual((rows[0]["userId"], rows[0]["userType"], rows[0]["traceId"], rows[0]["username"]),
                         (int(user_b), 2, "", username))
        self.assertGreater(rows[0]["id"], rows[1]["id"])
        self.assertEqual([row["result"] for row in page(token, tenant_b, username=username, status="true")["data"]["list"]],
                         [0])
        self.assertEqual([row["result"] for row in page(token, tenant_b, username=username, status="false")["data"]["list"]],
                         [10])
        self.assertEqual(api("GET", "/system/login-log/get", token=token, tenant_id=tenant_b, query={"id": rows[0]["id"]}),
                         ok(rows[0]))

        # 根管理员所在租户看不到租户 B 的登录日志
        root_tenant = root_admin()["tenant_id"]
        self.assertEqual(page(None, root_tenant, username=username)["data"], {"list": [], "total": 0})
        self.assertEqual(api("GET", "/system/login-log/get", tenant_id=root_tenant, query={"id": rows[0]["id"]}), ok(None))

        # 参数校验先于权限；无权限 403
        _, _, plain_name, plain_password = granted_user(tenant_b, [])
        plain = login_token(tenant_b, plain_name, plain_password)
        self.assertEqual(page(plain, tenant_b, pageSize=201), invalid("每页条数最大值为 200"))
        self.assertEqual(page(plain, tenant_b, status="maybe")["code"], 400)
        self.assertEqual(page(plain, tenant_b, createTime="not-a-time")["code"], 400)
        self.assertEqual(api("GET", "/system/login-log/get", token=plain, tenant_id=tenant_b)["code"], 400)
        self.assertEqual(page(plain, tenant_b), FORBIDDEN)
        self.assertEqual(api("GET", "/system/login-log/get", token=plain, tenant_id=tenant_b, query={"id": rows[0]["id"]}),
                         FORBIDDEN)

    def test_filters_on_fixture_rows(self):
        tenant_id = root_admin()["tenant_id"]
        name = "e2e-ll-" + tag()
        values = [
            # (result, user_ip, create_time, deleted)
            (0, "10.71.8.1", "2031-01-01 10:00:00", 0),
            (10, "10.71.8.2", "2031-01-02 10:00:00", 0),
            (31, "10.72.9.3", "2031-01-03 10:00:00", 0),
            (0, "10.72.9.4", "2031-01-04 10:00:00", 1),
        ]
        rows = ", ".join(
            f"(100, 'trace-x', 7, 2, {sql_string(name)}, {result}, {sql_string(ip)}, 'ua-{i}', '{created}', "
            f"'{created}', b'{deleted}', {tenant_id})"
            for i, (result, ip, created, deleted) in enumerate(values))
        run_sql("INSERT INTO system_login_log (log_type, trace_id, user_id, user_type, username, result, user_ip, "
                f"user_agent, create_time, update_time, deleted, tenant_id) VALUES {rows};")
        ids = [int(row[0]) for row in run_sql(
            f"SELECT id FROM system_login_log WHERE username = {sql_string(name)} ORDER BY id;")]

        def results(**query):
            data = page(None, tenant_id, username=name, **query)["data"]
            return [row["result"] for row in data["list"]], data["total"]

        self.assertEqual(results(), ([31, 10, 0], 3))
        self.assertEqual(results(status="false"), ([31, 10], 2))
        self.assertEqual(results(status="true"), ([0], 1))
        self.assertEqual(results(userIp="71.8"), ([10, 0], 2))
        self.assertEqual(results(createTime=["2031-01-02 00:00:00", "2031-01-03 23:59:59"]), ([31, 10], 2))
        self.assertEqual(results(createTime="2031-01-02 12:00:00"), ([31], 1))
        self.assertEqual(results(pageSize=1, pageNo=2), ([10], 3))

        got = api("GET", "/system/login-log/get", tenant_id=tenant_id, query={"id": ids[2]})["data"]
        self.assertEqual({key: got[key] for key in KEYS if key != "createTime"},
                         {"id": ids[2], "logType": 100, "userId": 7, "userType": 2, "traceId": "trace-x",
                          "username": name, "result": 31, "userIp": "10.72.9.3", "userAgent": "ua-2"})
        # 逻辑删除的行按不存在
        self.assertEqual(api("GET", "/system/login-log/get", tenant_id=tenant_id, query={"id": ids[3]}), ok(None))


if __name__ == "__main__":
    unittest.main()
