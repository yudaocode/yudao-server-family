"""PHP 地区接口与 e2e/go/test_system_ip.py 不同的部分（php/AGENTS.md 第 12、13 节）。

地区树（/system/area/tree）照 Java 实现，由共用用例 test_system_ip.AreaTest.test_tree 断言数据；这里断言权限部分：
只要求登录（没有任何菜单权限的用户也能取到 34 个省级节点），未登录 401，用户 App 的地区树不登记。

IP 库的读取方式待定，/system/area/get-by-ip 先照 Java 校验必填的 ip（缺少时「请求参数缺失:ip」），再返回 501
「功能未实现/未开启」；共用用例 test_get_by_ip、test_login_only 在 run_tests.py 排除。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：AreaController（没有 @PreAuthorize、@PermitAll）、
AppAreaController（/app-api，@PermitAll，家族首版不登记）。
"""

import unittest

from e2e_support import create_tenant, request
from test_auth_login import UNAUTHORIZED
from test_system_admin import api, error, granted_user, login_token, tag

NOT_IMPLEMENTED = error(501, "功能未实现/未开启")


class AreaAccessTest(unittest.TestCase):
    maxDiff = None

    def test_tree_requires_login_only(self):
        tenant = create_tenant("e2e-php-area-" + tag())
        _, _, username, password = granted_user(tenant, [])
        token = login_token(tenant, username, password)
        body = api("GET", "/system/area/tree", token=token, tenant_id=tenant)
        self.assertEqual(body["code"], 0, body)
        self.assertEqual(len(body["data"]), 34)
        self.assertEqual(request("GET", "/admin-api/system/area/tree"), UNAUTHORIZED)
        self.assertEqual(request("GET", "/app-api/system/area/tree"), UNAUTHORIZED)

    def test_get_by_ip_not_implemented(self):
        self.assertEqual(api("GET", "/system/area/get-by-ip"), error(400, "请求参数缺失:ip"))
        for ip in ("114.114.114.114", "", "abc"):
            self.assertEqual(api("GET", "/system/area/get-by-ip", query={"ip": ip}), NOT_IMPLEMENTED, ip)
        self.assertEqual(request("GET", "/admin-api/system/area/get-by-ip?ip=8.8.8.8"), UNAUTHORIZED)


if __name__ == "__main__":
    unittest.main()
