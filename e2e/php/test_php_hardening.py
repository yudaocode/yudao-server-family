"""PHP 专属的 HTTP E2E：首轮评审确认后修复的几处边界，经真实 nginx 与 PHP-FPM 验证。

- JSON 请求体超过 32 MiB：400「请求体过大，请调整后重试」（家族上限；php.ini 的 post_max_size 大于这个上限，
  否则 PHP 在入口前丢弃请求体，只能报「request body 缺失」）；
- tenant-id 请求头按 Java `NumberUtil.isNumber` + `Long.valueOf` 解析，`01` 是 1：其它租户的令牌带 `01` 越权 403。
"""

import secrets
import unittest

from e2e_support import create_admin, create_tenant, request, root_admin
from test_auth_login import LOGIN, PERMISSION_INFO, login, tenant_headers

TOO_LARGE = {"code": 400, "msg": "请求体过大，请调整后重试", "data": None}


class PhpHardeningTest(unittest.TestCase):
    maxDiff = None

    def test_json_body_over_limit(self):
        # 32 MiB 加 1 字节：合法 JSON（字符串里填充），超过上限即拒绝，不解析
        padding = 32 * 1024 * 1024 + 1 - len(b'{"username":""}')
        data = b'{"username":"' + b"a" * padding + b'"}'
        self.assertEqual(len(data), 32 * 1024 * 1024 + 1)
        headers = {**tenant_headers(), "Content-Type": "application/json"}
        self.assertEqual(request("POST", LOGIN, headers=headers, data=data), TOO_LARGE)
        # 恰好 32 MiB 不触发上限，按普通校验失败
        body = request("POST", LOGIN, headers=headers, data=data[:-3] + b'"}')
        self.assertNotEqual(body, TOO_LARGE)

    def test_tenant_header_with_leading_zero(self):
        root = root_admin()
        body = login(root["username"], root["password"], headers=tenant_headers(root["tenant_id"]))
        self.assertEqual(body["code"], 0, body)
        token = body["data"]["accessToken"]
        padded = "0" + str(root["tenant_id"])
        self.assertEqual(request("GET", PERMISSION_INFO, headers={"tenant-id": padded, "Authorization": "Bearer " + token})["code"], 0)

        other = create_tenant("e2e-php-zero-" + secrets.token_hex(3))
        username, password = "e2ezero" + secrets.token_hex(3), "Pw" + secrets.token_hex(3)
        create_admin(other, username, password)
        body = login(username, password, headers=tenant_headers(other))
        self.assertEqual(body["code"], 0, body)
        self.assertEqual(request("GET", PERMISSION_INFO, headers={"tenant-id": padded, "Authorization": "Bearer " + body["data"]["accessToken"]}),
                         {"code": 403, "msg": "您无权访问该租户的数据", "data": None})


if __name__ == "__main__":
    unittest.main()
