"""PHP 已登记的、与 Java 不同的行为（php/AGENTS.md 第 13 节），由本文件断言 PHP 的实际结果。"""

import unittest

from e2e_support import request
from test_auth_login import LOGIN, login_body, tenant_headers


class PhpDifferencesTest(unittest.TestCase):
    maxDiff = None

    def test_social_binding_is_not_implemented(self):
        # 账号密码校验通过后才判断社交绑定；社交登录排在 P2，返回 501
        body = login_body()
        body.update({"socialType": 10, "socialCode": "c", "socialState": "s"})
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body),
                         {"code": 501, "msg": "功能未实现/未开启", "data": None})
        # 密码错误时仍先报账号密码不正确
        body = login_body(password="wrong123")
        body.update({"socialType": 10, "socialCode": "c", "socialState": "s"})
        self.assertEqual(request("POST", LOGIN, headers=tenant_headers(), body=body)["code"], 1002000000)


if __name__ == "__main__":
    unittest.main()
