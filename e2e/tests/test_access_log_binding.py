"""访问日志参数与返回码。"""

import json
import unittest

from e2e_support import request, root_admin
from test_auth_login import PERMISSION_INFO, UNAUTHORIZED, bearer, tenant_headers
from test_infra_apilog import access_rows, ua_marker
from test_system_admin import FORBIDDEN, error, granted_user, login_token, root_token, tag


class AccessLogBindingTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = root_admin()
        self.tenant = str(self.root["tenant_id"])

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
