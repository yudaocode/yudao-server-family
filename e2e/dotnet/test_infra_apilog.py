"""Infra API 访问日志与错误日志的 HTTP E2E（主实例）：/admin-api 请求结束后异步写访问日志（参数表与 JSON 请求体脱敏、
CommonResult 的结果码、处理器的模块与操作名），系统异常写错误日志，错误日志的处理状态只能改一次，两张表按租户隔离，
管理接口的权限码。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- ApiAccessLogFilter#buildApiAccessLog（SANITIZE_KEYS、query 为参数表 JSON 字符串、body 为脱敏后的 JSON 字符串、
  @Tag.name / @Operation.summary、GET→1 POST→2）、GlobalExceptionHandler#createExceptionLog（query 为 JSON 对象）
- ApiErrorLogServiceImpl#updateApiErrorLogProcess（API_ERROR_LOG_NOT_FOUND、API_ERROR_LOG_PROCESSED）
- ApiAccessLogController、ApiErrorLogController 的权限码；两张表的实体继承 TenantBaseDO
参数配置创建不记 value 是家族约定（与 Go 第 13 节一致）。
"""

import json
import time
import unittest
import urllib.parse

from e2e_support import create_tenant, request, root_admin, run_sql, sql_string
from test_auth_login import bearer, tenant_headers
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, api, error, granted_user, invalid, login_token, ok, root_token, tag

NOT_FOUND = error(1_001_002_000, "API 错误日志不存在")
PROCESSED = error(1_001_002_001, "API 错误日志已处理")

ACCESS_FIELDS = ["id", "traceId", "userId", "userType", "applicationName", "requestMethod", "requestUrl", "requestParams",
                 "responseBody", "userIp", "userAgent", "operateModule", "operateName", "operateType", "beginTime", "endTime",
                 "duration", "resultCode", "resultMsg", "createTime"]


def java_hash(text):
    """Java String#hashCode（按 UTF-16 码元）。"""
    h = 0
    data = text.encode("utf-16-be")
    for i in range(0, len(data), 2):
        h = (31 * h + ((data[i] << 8) | data[i + 1])) & 0xFFFFFFFF
    return h


def hashmap_json(pairs):
    """hutool getParamMap 得到的 HashMap 按 Java 遍历顺序输出的 JSON（键都少于 13 个，容量 16）。"""
    def bucket(item):
        h = java_hash(item[0])
        return (h ^ (h >> 16)) & 15
    ordered = sorted(enumerate(pairs), key=lambda entry: (bucket(entry[1]), entry[0]))
    return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + json.dumps(v, ensure_ascii=False)
                          for _, (k, v) in ordered) + "}"


def wait_rows(sql, timeout=10.0):
    """日志在请求之外异步写入：轮询到有结果为止。"""
    deadline = time.monotonic() + timeout
    while True:
        rows = run_sql(sql)
        if rows or time.monotonic() > deadline:
            return rows
        time.sleep(0.1)


def form_put(path, fields, tenant_id):
    """以根管理员发 PUT，参数放在 application/x-www-form-urlencoded 表单体里。"""
    headers = dict(bearer(root_token(), tenant_id))
    headers["Content-Type"] = "application/x-www-form-urlencoded"
    return request("PUT", "/admin-api" + path, headers=headers, data=urllib.parse.urlencode(fields).encode("utf-8"))


def access_row(url, marker):
    rows = wait_rows(
        "SELECT id, user_id, user_type, request_method, HEX(request_params), IFNULL(operate_module, 'NULL'), "
        "IFNULL(operate_name, 'NULL'), IFNULL(operate_type, 'NULL'), result_code, result_msg, tenant_id "
        f"FROM infra_api_access_log WHERE request_url = {sql_string(url)} "
        f"AND request_params LIKE {sql_string('%' + marker + '%')} ORDER BY id DESC LIMIT 1;")
    assert rows, f"没有等到访问日志 {url} {marker}"
    row = rows[0]
    # mysql -B 会把反斜杠转义成两个，按十六进制取回才是库里的原值
    row[4] = bytes.fromhex(row[4]).decode("utf-8")
    return row


class ApiAccessLogTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant = self.root["tenant_id"]

    def test_written_sanitized_and_queryable(self):
        marker = "e2e" + tag()
        page = api("GET", "/infra/config/page", tenant_id=self.tenant,
                   query={"pageNo": 1, "pageSize": 10, "key": marker, "accessToken": "secret" + marker})
        self.assertEqual(page["code"], 0, page)
        row = access_row("/admin-api/infra/config/page", marker)
        expected_query = hashmap_json([("pageNo", "1"), ("pageSize", "10"), ("key", marker)])
        self.assertEqual(row[1:], [str(self.root["user_id"]), "2", "GET",
                                   json.dumps({"query": expected_query, "body": None}, ensure_ascii=False, separators=(",", ":")),
                                   "管理后台 - 参数配置", "获取参数配置分页", "1", "0", "", self.tenant])

        # JSON 请求体：默认敏感键与参数配置的 value 都不记；POST 推断为新增
        create_marker = "e2e" + tag()
        created = api("POST", "/infra/config/create", {"category": "e2e", "name": create_marker, "key": "e2e.apilog." + create_marker,
                                                       "value": "v-secret", "visible": True, "oldPassword": "p"}, tenant_id=self.tenant)
        self.assertEqual(created["code"], 0, created)
        row = access_row("/admin-api/infra/config/create", create_marker)
        body = json.dumps({"category": "e2e", "name": create_marker, "key": "e2e.apilog." + create_marker, "visible": True},
                          ensure_ascii=False, separators=(",", ":"))
        self.assertEqual(json.loads(row[4]), {"query": None, "body": body})
        self.assertEqual(row[7:10], ["2", "0", ""])

        # 管理接口查得到，字段与 Java ApiAccessLogRespVO 一致
        got = api("GET", "/infra/api-access-log/get", tenant_id=self.tenant, query={"id": row[0]})["data"]
        self.assertEqual(list(got), ACCESS_FIELDS)
        self.assertEqual((got["requestUrl"], got["operateModule"], got["operateName"], got["operateType"], got["resultCode"],
                          got["responseBody"], got["applicationName"]),
                         ("/admin-api/infra/config/create", "管理后台 - 参数配置", "创建参数配置", 2, 0, None, "yudao-server"))
        listed = api("GET", "/infra/api-access-log/page", tenant_id=self.tenant,
                     query={"pageNo": 1, "pageSize": 100, "requestUrl": "/infra/config/create", "userId": self.root["user_id"],
                            "resultCode": 0})["data"]
        self.assertIn(int(row[0]), [item["id"] for item in listed["list"]])

    def test_result_codes_by_stage(self):
        # 参数校验失败在 MVC 内：结果码与提示照记
        marker = "e2e" + tag()
        self.assertEqual(api("GET", "/infra/config/page", tenant_id=self.tenant, query={"pageSize": 0, "key": marker}),
                         invalid("每页条数最小值为 1"))
        row = access_row("/admin-api/infra/config/page", marker)
        self.assertEqual(row[8:10], ["400", "请求参数不正确:每页条数最小值为 1"])

        # 登录过滤器直接写出的 401：没有处理器，结果码记 0 与空串，匿名用户的类型按路径
        marker = "e2e" + tag()
        self.assertEqual(request("GET", "/admin-api/infra/config/page?key=" + marker, headers=tenant_headers(self.tenant))["code"], 401)
        row = access_row("/admin-api/infra/config/page", marker)
        # 模块、操作名为 NULL，操作分类不写、取列默认值 0
        self.assertEqual([row[1], row[2], row[5], row[6], row[7], row[8], row[9]], ["0", "2", "NULL", "NULL", "0", "0", ""])

        # 系统异常：访问日志记 500，并写一条错误日志
        marker = "e2e" + tag()
        self.assertEqual(api("DELETE", "/infra/config/delete-list?ids=&marker=" + marker, tenant_id=self.tenant), SYSTEM_ERROR)
        row = access_row("/admin-api/infra/config/delete-list", marker)
        self.assertEqual(row[8:10], ["500", "系统异常"])


class ApiErrorLogTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant = self.root["tenant_id"]

    def test_error_log_and_process_once(self):
        marker = "e2e" + tag()
        self.assertEqual(api("DELETE", "/infra/config/delete-list", tenant_id=self.tenant, query={"ids": "", "marker": marker}),
                         SYSTEM_ERROR)
        rows = wait_rows(f"SELECT id FROM infra_api_error_log WHERE request_params LIKE {sql_string('%' + marker + '%')};")
        self.assertEqual(len(rows), 1)
        log_id = rows[0][0]
        got = api("GET", "/infra/api-error-log/get", tenant_id=self.tenant, query={"id": log_id})["data"]
        self.assertEqual((got["requestUrl"], got["requestMethod"], got["userId"], got["userType"], got["processStatus"],
                          got["processTime"], got["exceptionName"]),
                         ("/admin-api/infra/config/delete-list", "DELETE", self.root["user_id"], 2, 0, None,
                          "System.InvalidOperationException"))
        self.assertEqual(json.loads(got["requestParams"]), {"query": {"ids": "", "marker": marker}, "body": None})
        # 异常列只记安全摘要（类型与调用栈），不记消息原文（家族防御取舍，dotnet/AGENTS.md 第 13 节）
        self.assertEqual(got["exceptionMessage"], "InvalidOperationException")
        self.assertTrue(got["exceptionStackTrace"].startswith("System.InvalidOperationException\n   at "), got["exceptionStackTrace"])

        page = api("GET", "/infra/api-error-log/page", tenant_id=self.tenant,
                   query={"processStatus": 0, "requestUrl": "/infra/config/delete-list", "userId": self.root["user_id"]})["data"]
        self.assertIn(int(log_id), [item["id"] for item in page["list"]])

        self.assertEqual(api("PUT", "/infra/api-error-log/update-status", tenant_id=self.tenant,
                             query={"id": log_id, "processStatus": 1}), ok(True))
        self.assertEqual(run_sql(f"SELECT process_status, process_user_id, process_time IS NOT NULL, updater "
                                 f"FROM infra_api_error_log WHERE id = {log_id};"),
                         [["1", str(self.root["user_id"]), "1", str(self.root["user_id"])]])
        self.assertEqual(api("PUT", "/infra/api-error-log/update-status", tenant_id=self.tenant,
                             query={"id": log_id, "processStatus": 2}), PROCESSED)
        self.assertEqual(api("PUT", "/infra/api-error-log/update-status", tenant_id=self.tenant,
                             query={"id": 999_999_999, "processStatus": 1}), NOT_FOUND)
        self.assertEqual(api("PUT", "/infra/api-error-log/update-status", tenant_id=self.tenant, query={"id": log_id}),
                         error(400, "请求参数缺失:processStatus"))

    def test_update_status_reads_put_form(self):
        """Spring Boot 默认的 FormContentFilter：PUT 的 x-www-form-urlencoded 表单体合入请求参数，查询串的值在前。"""
        marker = "e2e" + tag()
        self.assertEqual(api("DELETE", "/infra/config/delete-list", tenant_id=self.tenant, query={"ids": "", "marker": marker}),
                         SYSTEM_ERROR)
        log_id = wait_rows(f"SELECT id FROM infra_api_error_log WHERE request_params LIKE {sql_string('%' + marker + '%')};")[0][0]
        # 查询串优先：表单里的编号被查询串的不存在编号盖过
        self.assertEqual(form_put("/infra/api-error-log/update-status?id=999999999", {"id": log_id, "processStatus": 1}, self.tenant),
                         NOT_FOUND)
        self.assertEqual(form_put("/infra/api-error-log/update-status", {"id": log_id, "processStatus": 1}, self.tenant), ok(True))
        self.assertEqual(run_sql(f"SELECT process_status FROM infra_api_error_log WHERE id = {log_id};"), [["1"]])
        form_marker = "e2e" + tag()
        self.assertEqual(form_put("/infra/api-error-log/update-status",
                                  {"id": log_id, "processStatus": 2, "marker": form_marker}, self.tenant), PROCESSED)
        # 表单体里的参数同样进访问日志的参数表（与接口绑定同一视图）
        row = access_row("/admin-api/infra/api-error-log/update-status", form_marker)
        query = json.loads(json.loads(row[4])["query"])
        self.assertEqual((query["id"], query["processStatus"], query["marker"]), (str(log_id), "2", form_marker))


class ApiLogTenantAndPermissionTest(unittest.TestCase):
    maxDiff = None

    def test_permissions_and_two_tenants(self):
        root = root_admin()
        _, _, username, password = granted_user(root["tenant_id"], [])
        token = login_token(root["tenant_id"], username, password)
        for method, path in (("GET", "/infra/api-access-log/page"), ("GET", "/infra/api-access-log/get?id=1"),
                             ("GET", "/infra/api-error-log/page"), ("GET", "/infra/api-error-log/get?id=1"),
                             ("PUT", "/infra/api-error-log/update-status?id=1&processStatus=1")):
            self.assertEqual(api(method, path, token=token, tenant_id=root["tenant_id"]), FORBIDDEN, path)

        other = create_tenant("e2e-apilog-" + tag())
        user_id, _, username, password = granted_user(other, ["infra:api-access-log:query", "infra:api-error-log:query"])
        other_token = login_token(other, username, password)
        marker = "e2e" + tag()
        self.assertEqual(api("GET", "/infra/api-access-log/page", token=other_token, tenant_id=other,
                             query={"requestUrl": marker})["code"], 0)
        row = access_row("/admin-api/infra/api-access-log/page", marker)
        self.assertEqual((row[1], row[5], row[6], row[10]), (str(user_id), "管理后台 - API 访问日志", "获得API 访问日志分页", other))
        own = api("GET", "/infra/api-access-log/get", token=other_token, tenant_id=other, query={"id": row[0]})["data"]
        self.assertEqual(own["id"], int(row[0]))
        # 根租户看不到另一租户的日志，反之亦然
        self.assertEqual(api("GET", "/infra/api-access-log/get", tenant_id=root["tenant_id"], query={"id": row[0]}), ok(None))
        self.assertEqual(api("GET", "/infra/api-access-log/page", tenant_id=root["tenant_id"],
                             query={"userId": user_id})["data"]["total"], 0)
        listed = api("GET", "/infra/api-access-log/page", token=other_token, tenant_id=other,
                     query={"pageSize": 100, "userId": root["user_id"]})["data"]
        self.assertEqual(listed["total"], 0)


if __name__ == "__main__":
    unittest.main()
