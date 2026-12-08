"""Infra API 访问日志与错误日志的 HTTP E2E（主实例，访问日志按默认开启）：写入的列、结果码的来源（统一响应与过滤器）、
请求参数脱敏与截断、租户、管理端查询与处理状态。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- ApiAccessLogFilter（过滤器在 Spring Security 外层；common_result 只由 GlobalResponseBodyHandler 设置，过滤器直接写出的
  401 记 0 与空串、没有处理器信息；query、body 都是 JSON 字符串；默认 16 个敏感键递归删除；operate_type 按方法推断）
- GlobalExceptionHandler#createExceptionLog（只有 defaultExceptionHandler 写错误日志；query 是对象）
- ApiAccessLogServiceImpl、ApiErrorLogServiceImpl（request_params 截到 8000、result_msg 截到 512，其它列不截断，超出列宽
  时写库失败、这条丢失；没有租户时 tenant_id 为 0）
- ApiErrorLogController、ApiErrorLogServiceImpl#updateApiErrorLogProcess（1_001_002_000、1_001_002_001；状态值不校验）
- TenantVisitContextInterceptor（afterCompletion 换回用户自己的租户：访问日志记原租户，错误日志记访问的租户）
- TenantSecurityWebFilter 与 TenantIgnoreAspect：日志的租户取请求的租户编号，与路由是否忽略租户无关
- 有意差异（nodejs/AGENTS.md 第 13 节）：参数配置的创建与修改不把 value 写进 API 日志，文件登记不记 url；
  异常列按 V8 调用栈填写（exception.ts），调用帧只留文件名，SyntaxError 的原文不入库；客户端提前断开时访问日志按
  处理器实际写出的结果记录
"""

import json
import socket
import time
import unittest
import urllib.parse

from e2e_support import create_admin, create_menu, create_tenant, env, request, root_admin, run_sql, sql_string
from test_auth_login import LOGIN, PERMISSION_INFO, UNAUTHORIZED, bearer, tenant_headers
from test_system_admin import SYSTEM_ERROR, api, count, error, invalid, login_token, new_package, ok, root_token, tag
from test_system_compat import hold

NOT_FOUND = error(1_001_002_000, "API 错误日志不存在")
PROCESSED = error(1_001_002_001, "API 错误日志已处理")

ACCESS_COLUMNS = ["id", "user_id", "user_type", "application_name", "request_method", "request_url", "request_params",
                  "user_ip", "operate_module", "operate_name", "operate_type", "result_code", "result_msg", "creator",
                  "tenant_id", "duration >= 0", "end_time >= begin_time"]
ERROR_COLUMNS = ["id", "user_id", "user_type", "application_name", "request_method", "request_url", "request_params",
                 "exception_name", "exception_message", "exception_root_cause_message", "exception_class_name",
                 "exception_file_name", "exception_method_name", "exception_line_number > 0",
                 "exception_stack_trace", "process_status", "process_user_id", "creator", "tenant_id"]


def select_hex(table, columns, where):
    """按列读出一行行字典：文本列用 HEX 取回，避免 mysql -B 转义反斜杠与换行。"""
    exprs = [f"IF(({c}) IS NULL, 'NULL', HEX(CAST(({c}) AS CHAR)))" for c in columns]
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


def wait_query_running(pattern, timeout=10):
    """轮询 PROCESSLIST，直到有别的会话正在执行 LIKE pattern 的语句（服务与 run_sql 用同一个库用户，不需要 PROCESS 权限）。"""
    deadline = time.time() + timeout
    while run_sql("SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID() "
                  f"AND COMMAND = 'Query' AND INFO LIKE {sql_string(pattern)};")[0][0] == "0":
        if time.time() > deadline:
            raise AssertionError(f"{timeout} 秒内没有会话执行 {pattern}")
        time.sleep(0.05)


class AccessLogTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant = str(self.root["tenant_id"])

    def test_success_and_filter_level_401(self):
        # 写入并行，主键顺序不等于请求顺序：两次请求各用一个 User-Agent 标记定位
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
        # HEAD 由 GET 映射处理：模块与操作名取 GET 处理器的，operate_type 按请求方法推断为 OTHER（0）
        logged = ua_marker()
        status, _, body = request("HEAD", PERMISSION_INFO, headers={**bearer(root_token(), self.tenant), "User-Agent": logged},
                                  raw=True)
        self.assertEqual((status, body), (200, b""))
        rows = access_rows(logged)
        self.assertEqual([(r["request_method"], r["operate_module"], r["operate_name"], r["operate_type"], r["result_code"],
                           r["user_id"]) for r in rows], [
            ("HEAD", "管理后台 - 认证", "获取登录用户的权限信息", "0", "0", str(self.root["user_id"]))])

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
        # MySQL strict：超出列宽的部分只有空白时截掉并告警、照常写入，有其它字符时拒绝
        kept, spaced, tabbed = ua_marker(), ua_marker(), ua_marker()
        for agent, ip in ((kept, "1" * 50), (spaced, "1" * 50 + " 2"), (tabbed, "1" * 50 + "\t 2")):
            self.assertEqual(request("GET", PERMISSION_INFO, headers={**bearer(root_token(), self.tenant), "User-Agent": agent,
                                                                       "X-Forwarded-For": ip})["code"], 0)
        self.assertEqual(access_rows(kept)[0]["user_ip"], "1" * 50)
        time.sleep(1)
        for agent in (spaced, tabbed):
            self.assertEqual(select_hex("infra_api_access_log", ["id"], f"user_agent = {sql_string(agent)}"), [])

    def test_family_keys_dropped_before_handler(self):
        # 有意多删的键（参数配置的 value、文件登记的 url）在认证失败等过滤器提前结束、没有匹配到路由（Node 没有登记的
        # App 文件登记、405）时同样不记，这些行没有处理器信息；管理端文件登记匹配到处理器，按路由表记模块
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
        # 按 Go url.Parse 的规则拒绝的地址按系统异常（nodejs/AGENTS.md 第 13 节），错误日志的消息是固定文案
        marker = "e2e-apilog-secret-" + tag()
        agent = ua_marker()
        out = request("POST", "/admin-api/infra/file/create", headers={**bearer(root_token(), self.tenant), "User-Agent": agent},
                      body={"configId": 1, "path": f"e2e/apilog-{tag()}/a.png", "name": "a.png", "size": 3,
                            "url": f"https://[::1/a.png?sig={marker}"})
        self.assertEqual(out, SYSTEM_ERROR)
        row = error_rows(agent)[0]
        self.assertEqual((row["exception_message"], row["exception_root_cause_message"]),
                         ("SystemError: 文件 URL 无法解析", "SystemError: 文件 URL 无法解析"))
        self.assertNotIn(marker, json.dumps(row, ensure_ascii=False))
        self.assertNotIn(marker, json.dumps(access_rows(agent)[0], ensure_ascii=False))

    def test_route_table_covers_login_log(self):
        # 第六阶段的路由表漏了登录日志两条（app-routes.spec.ts 发现）：模块与操作名来自 Java @Tag、@Operation
        for path, name in (("/admin-api/system/login-log/page?pageNo=1&pageSize=1", "获得登录日志分页列表"),
                           ("/admin-api/system/login-log/get?id=1", "获得登录日志")):
            with self.subTest(path=path):
                agent = ua_marker()
                self.assertEqual(request("GET", path, headers={**bearer(root_token(), self.tenant), "User-Agent": agent})["code"], 0)
                row = access_rows(agent)[0]
                self.assertEqual((row["operate_module"], row["operate_name"], row["operate_type"]),
                                 ("管理后台 - 登录日志", name, "1"))

    def test_client_disconnect_logs_actual_result(self):
        """客户端在处理器返回前断开：访问日志等处理器写完响应再记，结果码是实际处理结果，不是断开时刻的空结果。
        删除套餐先对套餐行加排他锁，后台事务对它持共享锁并在提交前建一个引用它的租户，处理器因此等到「使用中」。"""
        menu = int(create_menu("e2e 断开 " + tag(), f"e2e:{tag()}:gone", menu_type=3))
        package_id = new_package(self.tenant, "e2e 断开套餐 " + tag(), [menu])
        thread = hold(f"SELECT id FROM system_tenant_package WHERE id = {package_id} FOR SHARE",
                      "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, "
                      f"account_count) VALUES ({sql_string('e2e-断开-' + tag())}, 'e2e', 0, '', {package_id}, "
                      "'2099-01-01 00:00:00', 10)", auto_release=False)
        agent, token = ua_marker(), root_token()
        url = urllib.parse.urlsplit(env("E2E_BASE_URL"))
        head = (f"DELETE /admin-api/system/tenant-package/delete?id={package_id} HTTP/1.1\r\nHost: {url.netloc}\r\n"
                f"Authorization: Bearer {token}\r\ntenant-id: {self.tenant}\r\nUser-Agent: {agent}\r\n"
                "Connection: close\r\n\r\n")
        with socket.create_connection((url.hostname, url.port), timeout=10) as sock:
            sock.sendall(head.encode("utf-8"))
            # 确认处理器已在等套餐行的排他锁再计时断开，不靠固定时长（机器负载高时请求可能晚到）
            wait_query_running("%system_tenant_package%FOR UPDATE%")
            time.sleep(1.5)
        thread.join()
        row = access_rows(agent)[0]
        self.assertEqual((row["result_code"], row["result_msg"], row["operate_name"], row["operate_type"]),
                         ("1002016001", "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除", "删除租户套餐", "4"))
        # 耗时超过断开前等待的 1.5 秒：处理器确实在断开之后才写完响应
        duration = int(select_hex("infra_api_access_log", ["duration"], f"user_agent = {sql_string(agent)}")[0]["duration"])
        self.assertGreater(duration, 1500)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_tenant_package WHERE id = {package_id} AND deleted = b'0';"), 1)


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
        message = "SystemError: ConfigMapper#selectByIds 的编号集合为空（IN ()）"
        self.assertTrue(stack.startswith(message + "\n\tat ConfigService.deleteConfigList("), stack)
        self.assertEqual({k: v for k, v in row.items() if k != "id"}, {
            "user_id": str(self.root["user_id"]), "user_type": "2", "application_name": "yudao-server",
            "request_method": "DELETE", "request_url": "/admin-api/infra/config/delete-list",
            "request_params": '{"query":{"ids":""},"body":null}',
            "exception_name": "SystemError", "exception_message": message, "exception_root_cause_message": message,
            "exception_class_name": "ConfigService", "exception_file_name": "config.service.js",
            "exception_method_name": "deleteConfigList", "exception_line_number > 0": "1", "process_status": "0",
            "process_user_id": "0", "creator": str(self.root["user_id"]), "tenant_id": self.tenant})
        access = access_rows(agent)[0]
        self.assertEqual((access["result_code"], access["result_msg"], access["operate_type"], access["operate_name"]),
                         ("500", "系统异常", "4", "批量删除参数配置"))

    def test_malformed_json_not_in_exception_columns(self):
        # Jackson 解析失败经 defaultExceptionHandler 写错误日志；V8 的 SyntaxError 消息带出错位置附近的原文，异常列不保留，
        # 调用帧不带部署目录。request_params 的 body 经 ApiAccessLogFilter#sanitizeJson：解析失败为 null，不回退原文
        agent, probe = ua_marker(), "zq" + tag()[:4]
        status, _, payload = request("POST", "/admin-api/infra/config/create", raw=True, data=f'{{"key":{probe}}}'.encode(),
                                     headers={**bearer(root_token(), self.tenant), "User-Agent": agent,
                                              "Content-Type": "application/json"})
        self.assertEqual((status, json.loads(payload)), (200, SYSTEM_ERROR))
        row = error_rows(agent)[0]
        exception = {k: v for k, v in row.items() if k.startswith("exception_")}
        self.assertNotIn(probe, json.dumps(exception, ensure_ascii=False))
        self.assertEqual(json.loads(row["request_params"]), {"query": {}, "body": None})
        self.assertEqual(row["exception_name"], "SystemError")
        self.assertEqual(row["exception_message"], "SystemError: 请求体 JSON 格式不正确")
        self.assertTrue(row["exception_root_cause_message"].startswith("SyntaxError: [已省略语法错误原文]"), row)
        self.assertIn("\nCaused by: SyntaxError: [已省略语法错误原文]", row["exception_stack_trace"])
        frames = [line for line in row["exception_stack_trace"].split("\n") if line.startswith("\tat ")]
        self.assertTrue(frames, row["exception_stack_trace"])
        for line in frames:
            self.assertNotRegex(line, r"[/\\]")
        self.assertNotRegex(row["exception_file_name"], r"[/\\]")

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

        update = lambda **query: api("PUT", "/infra/api-error-log/update-status", tenant_id=self.tenant, query=query)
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
