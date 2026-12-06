"""PHP API 访问日志与错误日志的补充 HTTP E2E：run_tests.py 排除的 e2e/go/test_infra_apilog 用例的 PHP 写法，以及结果码
来源（过滤器 / Spring MVC）的其它分支。断言来源与 e2e/go/test_infra_apilog.py 相同（Java 基线 @ 9be291b8）：
- ApiAccessLogFilter：common_result 只由 GlobalResponseBodyHandler 设置；过滤器直接写出的 401、越权租户 403 记 0 与空串，
  没有处理器信息；处理器里的 403、拦截器里切换租户的 403、未匹配路由的 404 记真实结果码
- GlobalExceptionHandler#buildExceptionLog：异常列按 PHP 的类名、函数名与文件名（php/AGENTS.md 第 13 节）

与 e2e/go 的差异：user_ip 是 Nginx 看到的连接地址（容器网关），不是 127.0.0.1，这里只断言非空。
"""

import json
import unittest

from e2e_support import request, root_admin
from test_auth_login import PERMISSION_INFO, UNAUTHORIZED, bearer, tenant_headers
from test_infra_apilog import access_rows, error_rows, ua_marker
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, error, granted_user, login_token, root_token, tag


class PhpAccessLogTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant = str(self.root["tenant_id"])

    def test_success_and_filter_level_401(self):
        agent, anonymous = ua_marker(), ua_marker()
        body = request("GET", PERMISSION_INFO + "?x=1&x=2&token=t&refresh_token=r",
                       headers={**bearer(root_token(), self.tenant), "User-Agent": agent})
        self.assertEqual(body["code"], 0)
        self.assertEqual(request("GET", PERMISSION_INFO, headers={**tenant_headers(self.tenant), "User-Agent": anonymous}),
                         UNAUTHORIZED)
        rows = access_rows(agent) + access_rows(anonymous)
        self.assertEqual(len(rows), 2, rows)
        for row in rows:
            row.pop("id")
            self.assertTrue(row.pop("user_ip"))
        self.assertEqual(rows[0], {
            "user_id": str(self.root["user_id"]), "user_type": "2", "application_name": "yudao-server",
            "request_method": "GET", "request_url": PERMISSION_INFO,
            "request_params": '{"query":"{\\"x\\":\\"1,2\\"}","body":null}',
            "operate_module": "管理后台 - 认证", "operate_name": "获取登录用户的权限信息", "operate_type": "1",
            "result_code": "0", "result_msg": "", "creator": "", "tenant_id": self.tenant,
            "duration >= 0": "1", "end_time >= begin_time": "1"})
        self.assertEqual(rows[1], {
            **rows[0], "user_id": "0", "request_params": '{"query":null,"body":null}', "operate_module": None,
            "operate_name": None, "operate_type": "0"})

    def test_result_code_sources(self):
        # 处理器里判定权限码的 403、拦截器里切换租户的 403、未匹配路由的 404 经 Spring MVC 写出，记真实结果码；
        # 越权租户的 403 在过滤器，记 0 与空串、没有处理器信息
        _, _, username, password = granted_user(self.tenant, [])
        plain = login_token(self.tenant, username, password)
        cases = (
            ("GET", "/admin-api/system/user/page", bearer(plain, self.tenant), FORBIDDEN,
             ("403", FORBIDDEN["msg"], "管理后台 - 用户", "获得用户分页列表", "1")),
            ("GET", "/admin-api/system/user/page", {**bearer(plain, self.tenant), "visit-tenant-id": "999999"},
             error(403, "您无权切换租户"), ("403", "您无权切换租户", "管理后台 - 用户", "获得用户分页列表", "1")),
            ("GET", "/admin-api/system/none-" + tag(), bearer(root_token(), self.tenant), None,
             ("404", None, None, None, "0")),
            ("GET", PERMISSION_INFO, bearer(root_token(), "999999"), error(403, "您无权访问该租户的数据"),
             ("0", "", None, None, "0")),
        )
        for method, path, headers, want, expected in cases:
            with self.subTest(path=path, headers=sorted(headers)):
                agent = ua_marker()
                out = request(method, path, headers={**headers, "User-Agent": agent})
                if want is not None:
                    self.assertEqual(out, want)
                else:
                    self.assertEqual(out["code"], 404, out)
                row = access_rows(agent)[0]
                got = (row["result_code"], row["result_msg"], row["operate_module"], row["operate_name"], row["operate_type"])
                if expected[1] is None:
                    self.assertEqual(row["result_msg"], out["msg"])
                    got = got[:1] + (None,) + got[2:]
                self.assertEqual(got, expected)

    def test_family_keys_dropped_before_handler(self):
        # 参数配置写入的 value 在过滤器提前结束（未登录、越权租户）与方法不匹配（405）时同样不记，这些行没有处理器信息
        marker = "e2e-apilog-secret-" + tag()
        config = {"category": "e2e", "name": "e2e", "key": "e2e.apilog." + tag(), "value": marker, "visible": False}
        invalid_token = {"Authorization": "Bearer e2e-invalid-" + tag()}
        cases = (
            ("POST", "/admin-api/infra/config/create", {**tenant_headers(self.tenant), **invalid_token}, config, UNAUTHORIZED),
            ("PUT", "/admin-api/infra/config/update", {**tenant_headers(self.tenant), **invalid_token}, {**config, "id": 1},
             UNAUTHORIZED),
            ("POST", "/admin-api/infra/config/create", bearer(root_token(), "999999"), config,
             error(403, "您无权访问该租户的数据")),
            ("PUT", "/admin-api/infra/config/create", bearer(root_token(), self.tenant), config,
             error(405, "请求方法不正确:Request method 'PUT' is not supported")),
        )
        for method, path, headers, body, want in cases:
            with self.subTest(method=method, path=path, headers=sorted(headers)):
                agent = ua_marker()
                self.assertEqual(request(method, path, headers={**headers, "User-Agent": agent}, body=body), want)
                row = access_rows(agent)[0]
                self.assertNotIn(marker, json.dumps(row, ensure_ascii=False))
                self.assertIn('"key\\":\\"', row["request_params"])
                self.assertIsNone(row["operate_module"])


class PhpErrorLogTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant = str(self.root["tenant_id"])

    def test_system_error_written_with_access_log(self):
        agent = ua_marker()
        out = request("DELETE", "/admin-api/infra/config/delete-list?ids=&password=p",
                      headers={**bearer(root_token(), self.tenant), "User-Agent": agent})
        self.assertEqual(out, SYSTEM_ERROR)
        row = error_rows(agent)[0]
        stack = row.pop("exception_stack_trace")
        message = "RuntimeException: selectByIds 的编号集合为空（MyBatis 拼出 IN ()）"
        self.assertTrue(stack.startswith(message + "\n\tat app\\infra\\config\\ConfigService.deleteConfigList(ConfigService.php:"),
                        stack)
        # 栈只带文件名，不带部署路径
        self.assertNotIn("/app/", stack)
        self.assertEqual({k: v for k, v in row.items() if k != "id"}, {
            "user_id": str(self.root["user_id"]), "user_type": "2", "application_name": "yudao-server",
            "request_method": "DELETE", "request_url": "/admin-api/infra/config/delete-list",
            "request_params": '{"query":{"ids":""},"body":null}',
            "exception_name": "RuntimeException", "exception_message": message, "exception_root_cause_message": message,
            "exception_class_name": "app\\infra\\config\\ConfigService", "exception_file_name": "ConfigService.php",
            "exception_method_name": "deleteConfigList", "exception_line_number > 0": "1", "process_status": "0",
            "process_user_id": "0", "creator": str(self.root["user_id"]), "tenant_id": self.tenant})
        access = access_rows(agent)[0]
        self.assertEqual((access["result_code"], access["result_msg"], access["operate_type"], access["operate_name"]),
                         ("500", "系统异常", "4", "批量删除参数配置"))

    def test_unparsable_file_url_error_hides_url(self):
        # 前端直传登记的 URL 按 Go url.Parse 的规则拒绝时按系统异常（同 Go，php/AGENTS.md 第 13 节）：错误日志的消息是
        # 固定文案，不带原 URL；访问日志的请求参数按家族规则删掉 url
        marker = "e2e-apilog-secret-" + tag()
        agent = ua_marker()
        out = request("POST", "/admin-api/infra/file/create", headers={**bearer(root_token(), self.tenant), "User-Agent": agent},
                      body={"configId": 1, "path": f"e2e/apilog-{tag()}/a.png", "name": "a.png", "size": 3,
                            "url": f"https://[::1/a.png?sig={marker}"})
        self.assertEqual(out, SYSTEM_ERROR)
        row = error_rows(agent)[0]
        message = "RuntimeException: 文件 URL 无法解析"
        self.assertEqual((row["exception_name"], row["exception_message"], row["exception_root_cause_message"]),
                         ("RuntimeException", message, message))
        self.assertNotIn(marker, json.dumps(row, ensure_ascii=False))
        self.assertNotIn(marker, json.dumps(access_rows(agent)[0], ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
