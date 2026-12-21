"""HTTP 路由匹配。"""

import unittest

from e2e_support import request, root_admin
from test_auth_login import bearer, login

SIMPLE_LIST = "/admin-api/system/tenant/simple-list"
PERMISSION_INFO = "/admin-api/system/auth/get-permission-info"


def not_found(path):
    return {"code": 404, "msg": "请求地址不存在:" + path.lstrip("/"), "data": None}


def not_supported(method):
    return {"code": 405, "msg": f"请求方法不正确:Request method '{method}' is not supported", "data": None}


class RoutingHardeningTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        body = login()
        assert body["code"] == 0, body
        cls.headers = bearer(body["data"]["accessToken"])

    def test_method_override_is_ignored(self):
        # GET 路由带 _method=POST 仍按 GET 处理
        body = request("GET", SIMPLE_LIST + "?_method=POST", headers=self.headers)
        self.assertEqual(body["code"], 0, body)
        # POST 到只有 GET 的路由：表单 _method 与覆盖请求头都不生效
        self.assertEqual(request("POST", PERMISSION_INFO, headers={
            **self.headers, "Content-Type": "application/x-www-form-urlencoded",
            "X-HTTP-Method-Override": "GET"}, data=b"_method=GET"), not_supported("POST"))
        self.assertEqual(request("PUT", PERMISSION_INFO + "?_method=GET", headers=self.headers), not_supported("PUT"))

    def test_s_parameter_does_not_rewrite_path(self):
        self.assertEqual(request("GET", "/admin-api/system/none?s=" + SIMPLE_LIST, headers=self.headers),
                         not_found("/admin-api/system/none"))

    def test_exact_paths_only(self):
        for path in (SIMPLE_LIST + ".html", SIMPLE_LIST + "/", "/admin-api/system/tenant/Simple-List",
                     SIMPLE_LIST + "/extra", "/admin-api/system/tenant"):
            with self.subTest(path=path):
                self.assertEqual(request("GET", path, headers=self.headers), not_found(path.rstrip("/")))

    def test_head_on_get_route(self):
        status, headers, payload = request("HEAD", SIMPLE_LIST, headers=self.headers, raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(payload, b"")
        self.assertTrue(headers.get("Content-Type", "").startswith("application/json"), headers)
        # 未登录的 HEAD：拒绝同样是 HTTP 200 加 JSON（HEAD 没有响应体，业务码无法从这里观察）
        status, _, payload = request("HEAD", SIMPLE_LIST, raw=True)
        self.assertEqual((status, payload), (200, b""))

    def test_unauthenticated_unknown_route(self):
        self.assertEqual(request("GET", "/admin-api/system/none", headers={"tenant-id": root_admin()["tenant_id"]}),
                         {"code": 401, "msg": "账号未登录", "data": None})


if __name__ == "__main__":
    unittest.main()
