"""PHP 专属的 HTTP E2E：ThinkPHP 默认行为与 Java（Spring MVC 6 + Spring Security）不一致、PHP 侧已显式关掉的路由特性。

逐项对应 php/app/framework/web 的加固：
- 请求方法只认 REQUEST_METHOD：`_method` 参数与 X-HTTP-Method-Override 请求头不改写方法（HttpRequest#method）；
- 路径只认 PATH_INFO：`?s=` 不改写路径（HttpRequest#pathinfo）；
- 路由整段、区分大小写匹配，不去 `.html` 一类后缀，不忽略结尾斜杠（config/route.php）；
- GET 路由接受 HEAD（RouteTable），未登记的方法返回 405，未登记的路径返回 404。
带令牌请求，使拒绝发生在路由层（未登录时 Java 先由安全管线返回 401）。
"""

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
                self.assertEqual(request("GET", path, headers=self.headers), not_found(path))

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
