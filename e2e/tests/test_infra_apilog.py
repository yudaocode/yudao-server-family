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
- TenantSecurityWebFilter（忽略租户的 URL 只在没有租户编号时置 ignore）与 TenantIgnoreAspect（处理器返回后恢复）：
  日志的租户取请求的租户编号，与路由是否忽略租户无关
- 有意差异：参数配置的创建与修改不把 value 写进 API 日志（各端 AGENTS.md 第 13 节）
"""

import json
import socket
import time
import unittest
import urllib.parse

from apilog_fixtures import NOT_FOUND, PROCESSED, access_rows, error_rows, select_hex, ua_marker, wait_rows
from e2e_support import (
    create_admin,
    create_menu,
    create_tenant,
    env,
    is_sqlserver,
    request,
    root_admin,
    run_sql,
    sql_string,
    wait_blocked_update,
)
from test_auth_login import LOGIN, PERMISSION_INFO, UNAUTHORIZED, bearer, tenant_headers
from test_system_admin import (
    FORBIDDEN,
    SYSTEM_ERROR,
    GatedSession,
    api,
    count,
    error,
    granted_user,
    invalid,
    login_token,
    ok,
    root_token,
    tag,
)

__all__ = [
    "access_rows", "error_rows", "select_hex", "ua_marker", "wait_rows",
]


class AccessLogTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant = str(self.root["tenant_id"])

    def test_success_and_filter_level_401(self):
        # 写入协程并行，主键顺序不等于请求顺序：两次请求各用一个 User-Agent 标记定位
        agent, anonymous = ua_marker(), ua_marker()
        # 代理和直连服务使用同一测试地址，避免断言容器网桥的动态 IP。
        source = {"X-Forwarded-For": "192.0.2.37"}
        body = request("GET", PERMISSION_INFO + "?x=1&x=2&token=t&refresh_token=r",
                       headers={**source, **bearer(root_token(), self.tenant), "User-Agent": agent})
        self.assertEqual(body["code"], 0)
        # 匿名请求被 Spring Security 拦下：过滤器直接写出 401，访问日志结果码 0、提示为空、没有处理器信息
        self.assertEqual(request("GET", PERMISSION_INFO, headers={**source, **tenant_headers(self.tenant), "User-Agent": anonymous}),
                         UNAUTHORIZED)
        rows = access_rows(agent) + access_rows(anonymous)
        self.assertEqual(len(rows), 2, rows)
        for row in rows:
            row.pop("id")
        self.assertEqual(rows[0], {
            "user_id": str(self.root["user_id"]), "user_type": "2", "application_name": "yudao-server",
            "request_method": "GET", "request_url": PERMISSION_INFO,
            "request_params": '{"query":"{\\"x\\":\\"1,2\\"}","body":null}', "user_ip": source["X-Forwarded-For"],
            "operate_module": "管理后台 - 认证", "operate_name": "获取登录用户的权限信息", "operate_type": "1",
            "result_code": "0", "result_msg": "", "creator": None, "tenant_id": self.tenant,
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
        # 有意多删的键（参数配置的 value、文件登记的 url）在认证失败等过滤器提前结束、没有匹配到路由（没有登记的
        # App 文件登记、405）时同样不记，这些行没有处理器信息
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

    def test_unparsable_file_url_error_hides_url(self):
        # 错误日志只保留固定文案，不回显文件地址。
        marker = "e2e-apilog-secret-" + tag()
        agent = ua_marker()
        out = request("POST", "/admin-api/infra/file/create", headers={**bearer(root_token(), self.tenant), "User-Agent": agent},
                      body={"configId": 1, "path": f"e2e/apilog-{tag()}/a.png", "name": "a.png", "size": 3,
                            "url": f"https://[::1/a.png?sig={marker}"})
        self.assertEqual(out, SYSTEM_ERROR)
        row = error_rows(agent)[0]
        kind = row["exception_name"].split(".")[-1]
        self.assertTrue(kind)
        message = f"{kind}: 文件 URL 无法解析"
        self.assertEqual((row["exception_message"], row["exception_root_cause_message"]), (message, message))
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
        if is_sqlserver():
            self.skipTest("SQL Server 的 UPDLOCK 与夹具共享锁相容，无法复现 Java 的使用中删除并发顺序")
        menu = int(create_menu("e2e 断开 " + tag(), f"e2e:{tag()}:gone", menu_type=3))
        package = api("POST", "/system/tenant-package/create",
                      {"name": "e2e 断开套餐 " + tag(), "status": 0, "menuIds": [menu]}, tenant_id=self.tenant)
        self.assertEqual(package["code"], 0, package)
        package_id = package["data"]
        thread = GatedSession(f"SELECT id FROM system_tenant_package WHERE id = {package_id} FOR SHARE",
                      "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, "
                      f"account_count) VALUES ({sql_string('e2e-断开-' + tag())}, 'e2e', 0, '', {package_id}, "
                      "'2099-01-01 00:00:00', 10)")
        self.addCleanup(thread.close)
        thread.wait_at_gate()
        agent, token = ua_marker(), root_token()
        url = urllib.parse.urlsplit(env("E2E_BASE_URL"))
        head = (f"DELETE /admin-api/system/tenant-package/delete?id={package_id} HTTP/1.1\r\nHost: {url.netloc}\r\n"
                f"Authorization: Bearer {token}\r\ntenant-id: {self.tenant}\r\nUser-Agent: {agent}\r\n"
                "Connection: close\r\n\r\n")
        with socket.create_connection((url.hostname, url.port), timeout=10) as sock:
            sock.sendall(head.encode("utf-8"))
            # 确认处理器已在等套餐行的排他锁再计时断开，不靠固定时长（机器负载高时请求可能晚到）
            wait_blocked_update("system_tenant_package", statement="SELECT", holder=thread.connection)
            time.sleep(1.5)
        thread.open()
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

    def test_visit_tenant(self):
        visited = create_tenant("e2e-apilog-visit-" + tag())
        agent = ua_marker()
        self.trigger(agent, {"visit-tenant-id": str(visited)})
        # 错误日志在异常处理时写入，记访问的租户；访问日志在 afterCompletion 换回之后写入，记用户自己的租户
        self.assertEqual(error_rows(agent)[0]["tenant_id"], str(visited))
        self.assertEqual(access_rows(agent)[0]["tenant_id"], self.tenant)

    def test_page_validation(self):
        self.assertEqual(api("GET", "/infra/api-access-log/page", tenant_id=self.tenant, query={"pageNo": 1, "pageSize": 201}),
                         invalid("每页条数最大值为 200"))
        self.assertEqual(api("GET", "/infra/api-error-log/get", tenant_id=self.tenant), error(400, "请求参数缺失:id"))

    def test_system_error_written_with_access_log(self):
        agent = ua_marker()
        self.trigger(agent)
        row = error_rows(agent)[0]
        stack = row.pop("exception_stack_trace")
        # 日志里的异常类名、源码位置与栈格式由运行时决定，响应与持久化的内容必须匹配。
        got = api("GET", "/infra/api-error-log/get", tenant_id=self.tenant, query={"id": row["id"]})["data"]
        self.assertTrue(stack.strip())
        self.assertEqual(got["exceptionStackTrace"], stack)
        for key, field in (("exception_name", "exceptionName"), ("exception_message", "exceptionMessage"),
                           ("exception_root_cause_message", "exceptionRootCauseMessage"),
                           ("exception_class_name", "exceptionClassName"), ("exception_file_name", "exceptionFileName"),
                           ("exception_method_name", "exceptionMethodName")):
            value = row.pop(key)
            self.assertTrue(value, key)
            self.assertEqual(got[field], value, key)
        self.assertGreater(got["exceptionLineNumber"], 0)
        self.assertEqual({k: v for k, v in row.items() if k != "id"}, {
            "user_id": str(self.root["user_id"]), "user_type": "2", "application_name": "yudao-server",
            "request_method": "DELETE", "request_url": "/admin-api/infra/config/delete-list",
            "request_params": '{"query":{"ids":""},"body":null}',
            "exception_line_number > 0": "1", "process_status": "0", "process_user_id": "0",
            "creator": str(self.root["user_id"]), "tenant_id": self.tenant})
        access = access_rows(agent)[0]
        self.assertEqual((access["result_code"], access["result_msg"], access["operate_type"], access["operate_name"]),
                         ("500", "系统异常", "4", "批量删除参数配置"))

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
        for key in ("exception_name", "exception_message", "exception_root_cause_message", "exception_stack_trace"):
            self.assertTrue(row[key], key)
        self.assertNotRegex(row["exception_file_name"], r"[/\\]")
        self.assertNotIn(probe, json.dumps(access_rows(agent)[0], ensure_ascii=False))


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


def wait_for_log(sql, timeout=10.0):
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
    rows = wait_for_log(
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
        self.assertCountEqual(list(got), ACCESS_FIELDS)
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
        rows = wait_for_log(f"SELECT id FROM infra_api_error_log WHERE request_params LIKE {sql_string('%' + marker + '%')};")
        self.assertEqual(len(rows), 1)
        log_id = rows[0][0]
        got = api("GET", "/infra/api-error-log/get", tenant_id=self.tenant, query={"id": log_id})["data"]
        self.assertEqual((got["requestUrl"], got["requestMethod"], got["userId"], got["userType"], got["processStatus"],
                          got["processTime"]),
                         ("/admin-api/infra/config/delete-list", "DELETE", self.root["user_id"], 2, 0, None))
        self.assertEqual(json.loads(got["requestParams"]), {"query": {"ids": "", "marker": marker}, "body": None})
        self.assertTrue(got["exceptionName"])
        self.assertTrue(got["exceptionMessage"])
        self.assertTrue(got["exceptionStackTrace"])
        self.assertNotIn(marker, got["exceptionStackTrace"])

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
        log_id = wait_for_log(f"SELECT id FROM infra_api_error_log WHERE request_params LIKE {sql_string('%' + marker + '%')};")[0][0]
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
