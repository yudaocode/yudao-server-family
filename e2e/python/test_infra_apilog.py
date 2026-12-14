"""Infra API 访问日志与错误日志的 HTTP E2E（主实例，访问日志按默认开启）：写入的列、结果码的来源（统一响应与过滤器）、
请求参数脱敏与截断、租户、管理端查询与处理状态。沿用 e2e/go/test_infra_apilog.py（同一 Java 基线），按 Python 实现
调整的地方：

- 异常列按 python/AGENTS.md 第 13 节：exception_name 是 Python 异常类全名，class/file/method/line 取抛出处的帧；
- 文件 URL 无法解析时错误日志的异常类与消息是 Python 的 `FileUrlParseError`（固定文案，不带原地址）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- ApiAccessLogFilter（过滤器在 Spring Security 外层；common_result 只由 GlobalResponseBodyHandler 设置，过滤器直接写出的
  401 记 0 与空串、没有处理器信息；query、body 都是 JSON 字符串；默认 16 个敏感键递归删除；operate_type 按方法推断）
- GlobalExceptionHandler#createExceptionLog（只有 defaultExceptionHandler 写错误日志；query 是对象）
- ApiAccessLogServiceImpl、ApiErrorLogServiceImpl（request_params 截到 8000、result_msg 截到 512，其它列不截断，超出列宽
  时写库失败、这条丢失；没有租户时 tenant_id 为 0）
- ApiErrorLogController、ApiErrorLogServiceImpl#updateApiErrorLogProcess（1_001_002_000、1_001_002_001；状态值不校验）
- TenantVisitContextInterceptor（afterCompletion 换回用户自己的租户：访问日志记原租户，错误日志记访问的租户）
- TenantSecurityWebFilter 与 TenantIgnoreAspect：日志的租户取请求的租户编号，与路由是否忽略租户无关
- 有意差异：参数配置的创建与修改不把 value 写进 API 日志（与 Go 参照相同）
"""

import json
import time
import unittest

from e2e_support import create_admin, create_tenant, is_postgres, request, root_admin, run_sql, sql_string
from test_auth_login import LOGIN, PERMISSION_INFO, UNAUTHORIZED, bearer, tenant_headers
from test_system_admin import SYSTEM_ERROR, api, error, invalid, login_token, ok, root_token, tag

NOT_FOUND = error(1_001_002_000, "API 错误日志不存在")
PROCESSED = error(1_001_002_001, "API 错误日志已处理")

ACCESS_COLUMNS = ["id", "user_id", "user_type", "application_name", "request_method", "request_url", "request_params",
                  "user_ip", "operate_module", "operate_name", "operate_type", "result_code", "result_msg", "creator",
                  "tenant_id", "duration >= 0", "end_time >= begin_time"]
ERROR_COLUMNS = ["id", "user_id", "user_type", "application_name", "request_method", "request_url", "request_params",
                 "exception_name", "exception_message", "exception_root_cause_message", "exception_class_name",
                 "exception_file_name", "exception_method_name", "exception_line_number > 0",
                 "exception_stack_trace", "process_status", "process_user_id", "creator", "tenant_id"]


def _scalar(column):
    """比较表达式在 PostgreSQL 是布尔值（转文本为 true/false），先转成整数，与 MySQL 的 1/0 一致。"""
    if is_postgres() and any(op in column for op in (" >= ", " > ", " <= ", " < ", " = ", " IS ")):
        return f"CAST(({column}) AS INTEGER)"
    return f"({column})"


def select_hex(table, columns, where):
    """按列读出一行行字典：文本列用 HEX 取回，避免 mysql -B 转义反斜杠与换行。"""
    exprs = [f"IF(({c}) IS NULL, 'NULL', HEX(CAST({_scalar(c)} AS CHAR)))" for c in columns]
    rows = run_sql(f"SELECT {', '.join(exprs)} FROM {table} WHERE {where} ORDER BY id;")
    result = []
    for row in rows:
        result.append({c: None if v == "NULL" else bytes.fromhex(v).decode("utf-8") for c, v in zip(columns, row)})
    return result


def wait_rows(table, columns, where, count=1):
    """日志异步写入：轮询到条数够了为止（最多 10 秒）。"""
    deadline = time.time() + 10
    while True:
        rows = select_hex(table, columns, where)
        if len(rows) >= count or time.time() > deadline:
            return rows
        time.sleep(0.1)


def ua_marker():
    return "e2e-apilog-" + tag()


def access_rows(agent, count=1):
    return wait_rows("infra_api_access_log", ACCESS_COLUMNS, f"user_agent = {sql_string(agent)}", count)


def error_rows(agent, count=1):
    return wait_rows("infra_api_error_log", ERROR_COLUMNS, f"user_agent = {sql_string(agent)}", count)


class AccessLogTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant = str(self.root["tenant_id"])

    def test_success_and_filter_level_401(self):
        # 写入任务并行，主键顺序不等于请求顺序：两次请求各用一个 User-Agent 标记定位
        agent, anonymous = ua_marker(), ua_marker()
        body = request("GET", PERMISSION_INFO + "?x=1&x=2&token=t&refresh_token=r",
                       headers={**bearer(root_token(), self.tenant), "User-Agent": agent})
        self.assertEqual(body["code"], 0)
        # 匿名请求被 Spring Security 拦下：过滤器直接写出 401，访问日志结果码 0、提示为空、没有处理器信息
        self.assertEqual(request("GET", PERMISSION_INFO, headers={**tenant_headers(self.tenant), "User-Agent": anonymous}),
                         UNAUTHORIZED)
        rows = access_rows(agent) + access_rows(anonymous)
        self.assertEqual(len(rows), 2, rows)
        for row in rows:
            row.pop("id")
        self.assertEqual(rows[0], {
            "user_id": str(self.root["user_id"]), "user_type": "2", "application_name": "yudao-server",
            "request_method": "GET", "request_url": PERMISSION_INFO,
            "request_params": '{"query":"{\\"x\\":\\"1,2\\"}","body":null}', "user_ip": "127.0.0.1",
            "operate_module": "管理后台 - 认证", "operate_name": "获取登录用户的权限信息", "operate_type": "1",
            "result_code": "0", "result_msg": "", "creator": "", "tenant_id": self.tenant,
            "duration >= 0": "1", "end_time >= begin_time": "1"})
        self.assertEqual(rows[1], {
            **rows[0], "user_id": "0", "request_params": '{"query":null,"body":null}', "operate_module": None,
            "operate_name": None, "operate_type": "0"})

    def test_json_body_sanitized_and_service_error_code(self):
        agent, username = ua_marker(), "e2e-nobody-" + tag()
        out = request("POST", LOGIN, headers={**tenant_headers(self.tenant), "User-Agent": agent},
                      body={"username": username, "password": "secret", "nested": {"token": 1, "keep": [1.0, 1e7]}})
        self.assertNotEqual(out["code"], 0)
        row = access_rows(agent)[0]
        # 请求体解析后递归删除敏感键再紧凑输出：键序不变，浮点按 Java Double.toString
        self.assertEqual(row["request_params"], json.dumps({
            "query": None, "body": '{"username":"%s","nested":{"keep":[1.0,1.0E7]}}' % username}, separators=(",", ":")))
        # 业务异常经 GlobalExceptionHandler 返回 CommonResult：记真实的结果码与提示，匿名登录记 user_id 0
        self.assertEqual((row["result_code"], row["result_msg"], row["user_id"], row["operate_type"]),
                         (str(out["code"]), out["msg"], "0", "2"))

    def test_tenant_ignore_route_uses_request_tenant(self):
        # 忽略租户的路由：带 tenant-id 记该租户；登录但不带记用户的租户；匿名且不带才是 0
        other = str(create_tenant("e2e-apilog-ignore-" + tag()))
        path = "/admin-api/system/tenant/get-id-by-name?name=e2e-none-" + tag()
        cases = (
            ({"tenant-id": other}, other),
            ({"Authorization": "Bearer " + root_token()}, self.tenant),
            ({}, "0"),
        )
        for headers, want in cases:
            with self.subTest(headers=sorted(headers)):
                agent = ua_marker()
                self.assertEqual(request("GET", path, headers={**headers, "User-Agent": agent}), ok(None))
                row = access_rows(agent)[0]
                self.assertEqual((row["tenant_id"], row["operate_module"], row["operate_name"]),
                                 (want, "管理后台 - 租户", "使用租户名，获得租户编号"))

    def test_head_uses_get_handler_with_other_operate_type(self):
        # HEAD 由 GET 映射处理：模块与操作名取 GET 处理器的，operate_type 按请求方法推断为 OTHER（0）；
        # @PermitAll 的 GET 不放行 HEAD，匿名 HEAD 在过滤器返回未登录，没有处理器信息
        logged, anonymous = ua_marker(), ua_marker()
        status, _, body = request("HEAD", PERMISSION_INFO, headers={**bearer(root_token(), self.tenant), "User-Agent": logged},
                                  raw=True)
        self.assertEqual((status, body), (200, b""))
        path = "/admin-api/system/tenant/get-id-by-name?name=e2e-none-" + tag()
        status, _, body = request("HEAD", path, headers={"User-Agent": anonymous}, raw=True)
        self.assertEqual((status, body), (200, b""))
        rows = access_rows(logged) + access_rows(anonymous)
        self.assertEqual([(r["request_method"], r["operate_module"], r["operate_name"], r["operate_type"], r["result_code"],
                           r["user_id"]) for r in rows], [
            ("HEAD", "管理后台 - 认证", "获取登录用户的权限信息", "0", "0", str(self.root["user_id"])),
            ("HEAD", None, None, "0", "0", "0")])

    def test_config_value_not_logged(self):
        agent, marker = ua_marker(), "e2e-config-value-" + tag()
        out = request("POST", "/admin-api/infra/config/create", headers={**bearer(root_token(), self.tenant), "User-Agent": agent},
                      body={"category": "e2e", "name": "e2e", "key": "e2e.apilog." + tag(), "value": marker,
                            "visible": False})
        self.assertEqual(out["code"], 0, out)
        params = json.loads(access_rows(agent)[0]["request_params"])
        body = json.loads(params["body"])
        self.assertNotIn("value", body)
        self.assertEqual(body["visible"], False)
        self.assertNotIn(marker, json.dumps(params))

    def test_request_params_truncated_and_overlong_column_dropped(self):
        agent = ua_marker()
        out = request("POST", "/admin-api/infra/config/create", headers={**bearer(root_token(), self.tenant), "User-Agent": agent},
                      body={"category": "x" * 9000})
        self.assertEqual(out["code"], 400)
        row = access_rows(agent)[0]
        self.assertEqual(len(row["request_params"]), 8000)
        self.assertTrue(row["request_params"].endswith("..."))
        # user_ip 不截断：超出 varchar(50) 时写库失败，这条访问日志丢失（与 Java 一致），请求本身不受影响
        dropped = ua_marker()
        self.assertEqual(request("GET", PERMISSION_INFO, headers={**bearer(root_token(), self.tenant), "User-Agent": dropped,
                                                                   "X-Forwarded-For": "1" * 60})["code"], 0)
        time.sleep(1)
        self.assertEqual(select_hex("infra_api_access_log", ["id"], f"user_agent = {sql_string(dropped)}"), [])

    def test_overlong_column_keeps_mysql_trailing_space_rule(self):
        # MySQL strict：超出列宽的部分只有空白（空格与 \t\n\v\f\r）时截掉并告警、照常写入，有其它字符时拒绝。
        # X-Forwarded-For 的首段去掉首尾空白，超出 varchar(50) 的部分夹着空白再跟其它字符：照样写库失败、这条丢失
        kept, spaced, tabbed = ua_marker(), ua_marker(), ua_marker()
        for agent, ip in ((kept, "1" * 50), (spaced, "1" * 50 + " 2"), (tabbed, "1" * 50 + "\t 2")):
            self.assertEqual(request("GET", PERMISSION_INFO, headers={**bearer(root_token(), self.tenant), "User-Agent": agent,
                                                                       "X-Forwarded-For": ip})["code"], 0)
        self.assertEqual(access_rows(kept)[0]["user_ip"], "1" * 50)
        time.sleep(1)
        for agent in (spaced, tabbed):
            self.assertEqual(select_hex("infra_api_access_log", ["id"], f"user_agent = {sql_string(agent)}"), [])

    def test_family_keys_dropped_before_handler(self):
        # 有意多删的键（参数配置的 value、文件登记的 url）在认证失败等过滤器提前结束、没有匹配到路由（Python 没有
        # 登记的 App 文件登记、405）时同样不记，这些行没有处理器信息；登记成功的管理端文件登记同样不记 url
        marker = "e2e-apilog-secret-" + tag()
        config = {"category": "e2e", "name": "e2e", "key": "e2e.apilog." + tag(), "value": marker, "visible": False}
        record = {"configId": 1, "path": f"e2e/apilog-{tag()}/a.png", "name": "a.png", "size": 3,
                  "url": f"http://cdn.example/a.png?sig={marker}"}
        root = bearer(root_token(), self.tenant)
        invalid_token = {"Authorization": "Bearer e2e-invalid-" + tag()}
        cases = (
            ("POST", "/admin-api/infra/config/create", invalid_token, config, UNAUTHORIZED, None),
            ("PUT", "/admin-api/infra/config/update", invalid_token, {**config, "id": 1}, UNAUTHORIZED, None),
            ("PUT", "/admin-api/infra/config/create", root, config,
             error(405, "请求方法不正确:Request method 'PUT' is not supported"), None),
            ("POST", "/admin-api/infra/file/create", {}, record, UNAUTHORIZED, None),
            ("POST", "/app-api/infra/file/create", {}, record, UNAUTHORIZED, None),
            ("POST", "/admin-api/infra/file/create", root, record, None, "管理后台 - 文件存储"),
        )
        for method, path, headers, body, want, module in cases:
            with self.subTest(method=method, path=path, headers=sorted(headers)):
                agent = ua_marker()
                out = request(method, path, headers={**tenant_headers(self.tenant), **headers, "User-Agent": agent}, body=body)
                if want is None:
                    self.assertEqual(out["code"], 0, out)
                else:
                    self.assertEqual(out, want)
                row = access_rows(agent)[0]
                self.assertNotIn(marker, json.dumps(row, ensure_ascii=False))
                self.assertIn('"path\\":\\"' if "url" in body else '"key\\":\\"', row["request_params"])
                self.assertEqual(row["operate_module"], module)

    def test_unparsable_file_url_error_hides_url(self):
        # 按 Go url.Parse 拒绝的地址按系统异常（与 Java 的差异见 python/AGENTS.md 第 13 节），错误日志的消息是固定文案
        marker = "e2e-apilog-secret-" + tag()
        agent = ua_marker()
        out = request("POST", "/admin-api/infra/file/create", headers={**bearer(root_token(), self.tenant), "User-Agent": agent},
                      body={"configId": 1, "path": f"e2e/apilog-{tag()}/a.png", "name": "a.png", "size": 3,
                            "url": f"https://[::1/a.png?sig={marker}"})
        self.assertEqual(out, SYSTEM_ERROR)
        row = error_rows(agent)[0]
        self.assertEqual((row["exception_name"], row["exception_message"]),
                         ("app.infra.file.url.FileUrlParseError", "FileUrlParseError: 文件 URL 无法解析"))
        self.assertNotIn(marker, json.dumps(row, ensure_ascii=False))
        self.assertNotIn(marker, json.dumps(access_rows(agent)[0], ensure_ascii=False))


class ErrorLogTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant = str(self.root["tenant_id"])

    def trigger(self, agent, extra_headers=None):
        """ids= 空集合：Java selectByIds 生成 IN () 语法错误，按系统异常返回并写错误日志。"""
        out = request("DELETE", "/admin-api/infra/config/delete-list?ids=&password=p",
                      headers={**bearer(root_token(), self.tenant), "User-Agent": agent, **(extra_headers or {})})
        self.assertEqual(out, SYSTEM_ERROR)

    def test_system_error_written_with_access_log(self):
        agent = ua_marker()
        self.trigger(agent)
        row = error_rows(agent)[0]
        stack = row.pop("exception_stack_trace")
        self.assertTrue(stack.startswith("app.infra.config.service.SelectByIdsEmptyError: ConfigServiceImpl"), stack)
        self.assertIn("\n\tat app.infra.config.service.ConfigService.delete_config_list(service.py:", stack)
        message = "SelectByIdsEmptyError: ConfigServiceImpl#deleteConfigList selectByIds 空集合"
        self.assertEqual({k: v for k, v in row.items() if k != "id"}, {
            "user_id": str(self.root["user_id"]), "user_type": "2", "application_name": "yudao-server",
            "request_method": "DELETE", "request_url": "/admin-api/infra/config/delete-list",
            "request_params": '{"query":{"ids":""},"body":null}',
            "exception_name": "app.infra.config.service.SelectByIdsEmptyError",
            "exception_message": message, "exception_root_cause_message": message,
            "exception_class_name": "app.infra.config.service.ConfigService",
            "exception_file_name": "service.py", "exception_method_name": "delete_config_list",
            "exception_line_number > 0": "1", "process_status": "0", "process_user_id": "0",
            "creator": str(self.root["user_id"]), "tenant_id": self.tenant})
        access = access_rows(agent)[0]
        self.assertEqual((access["result_code"], access["result_msg"], access["operate_type"], access["operate_name"]),
                         ("500", "系统异常", "4", "批量删除参数配置"))

    def test_visit_tenant(self):
        visited = create_tenant("e2e-apilog-visit-" + tag())
        agent = ua_marker()
        self.trigger(agent, {"visit-tenant-id": str(visited)})
        # 错误日志在异常处理时写入，记访问的租户；访问日志在 afterCompletion 换回之后写入，记用户自己的租户
        self.assertEqual(error_rows(agent)[0]["tenant_id"], str(visited))
        self.assertEqual(access_rows(agent)[0]["tenant_id"], self.tenant)

    def test_admin_query_and_update_status(self):
        agent = ua_marker()
        self.trigger(agent)
        log_id = int(error_rows(agent)[0]["id"])
        access_id = int(access_rows(agent)[0]["id"])

        got = api("GET", "/infra/api-error-log/get", tenant_id=self.tenant, query={"id": log_id})["data"]
        self.assertEqual((got["id"], got["processStatus"], got["processTime"], got["processUserId"], got["userAgent"]),
                         (log_id, 0, None, 0, agent))
        self.assertIsInstance(got["exceptionTime"], int)
        page = api("GET", "/infra/api-error-log/page", tenant_id=self.tenant,
                   query={"pageNo": 1, "pageSize": 10, "requestUrl": "config/delete-list", "processStatus": 0,
                          "userId": self.root["user_id"]})["data"]
        self.assertIn(log_id, [item["id"] for item in page["list"]])
        self.assertEqual([item["id"] for item in page["list"]], sorted([item["id"] for item in page["list"]], reverse=True))

        access = api("GET", "/infra/api-access-log/get", tenant_id=self.tenant, query={"id": access_id})["data"]
        self.assertEqual((access["id"], access["resultCode"], access["operateType"], access["responseBody"]),
                         (access_id, 500, 4, None))
        page = api("GET", "/infra/api-access-log/page", tenant_id=self.tenant,
                   query={"pageNo": 1, "pageSize": 200, "resultCode": 500, "duration": 0,
                          "requestUrl": "config/delete-list"})["data"]
        self.assertIn(access_id, [item["id"] for item in page["list"]])

        def update(**query):
            return api("PUT", "/infra/api-error-log/update-status", tenant_id=self.tenant, query=query)

        self.assertEqual(update(id=log_id), error(400, "请求参数缺失:processStatus"))
        self.assertEqual(update(id=999_999_999, processStatus=1), NOT_FOUND)
        self.assertEqual(update(id=log_id, processStatus=99), ok(True))
        self.assertEqual(update(id=log_id, processStatus=1), PROCESSED)
        got = api("GET", "/infra/api-error-log/get", tenant_id=self.tenant, query={"id": log_id})["data"]
        self.assertEqual((got["processStatus"], got["processUserId"]), (99, self.root["user_id"]))
        self.assertIsInstance(got["processTime"], int)

        # 两张表按租户：其它租户的管理员看不到、改不了
        other = create_tenant("e2e-apilog-other-" + tag())
        username, password = "e2eal" + tag(), "pass1234"
        create_admin(other, username, password)
        token = login_token(other, username, password)
        self.assertEqual(api("GET", "/infra/api-error-log/get", token=token, tenant_id=other, query={"id": log_id}), ok(None))
        self.assertEqual(api("GET", "/infra/api-access-log/get", token=token, tenant_id=other, query={"id": access_id}), ok(None))
        self.assertEqual(api("PUT", "/infra/api-error-log/update-status", token=token, tenant_id=other,
                             query={"id": log_id, "processStatus": 1}), NOT_FOUND)

    def test_page_validation(self):
        self.assertEqual(api("GET", "/infra/api-access-log/page", tenant_id=self.tenant, query={"pageNo": 1, "pageSize": 201}),
                         invalid("每页条数最大值为 200"))
        self.assertEqual(api("GET", "/infra/api-error-log/get", tenant_id=self.tenant), error(400, "请求参数缺失:id"))


if __name__ == "__main__":
    unittest.main()
