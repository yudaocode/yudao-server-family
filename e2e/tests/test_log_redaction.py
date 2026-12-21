"""请求体 JSON 解析失败时，错误分类保持 Java 的系统异常，服务日志不带请求体原文。

V8 的 JSON.parse 报错消息带出错位置前后各 10 个字符的原文。这里把 run.sh 生成的 6 位探针（E2E_LOG_PROBE）放在
出错位置附近，探针完整进入原始报错（Node 24.17 实测）；run.sh 在全部用例结束后检查三个实例的日志里没有探针，并确认出现过 SyntaxError
的系统异常记录。断言来源（Java 基线 9be291b8）：GlobalExceptionHandler#methodArgumentTypeInvalidFormatExceptionHandler
对非类型错误、非缺少请求体的解析失败交给 defaultExceptionHandler（500「系统异常」）。
"""

import os
import secrets
import unittest

from e2e_support import request, root_admin

LOGIN = "/admin-api/system/auth/login"
SYSTEM_ERROR = {"code": 500, "msg": "系统异常", "data": None}


class LogRedactionTest(unittest.TestCase):
    def test_malformed_json_returns_system_error(self):
        probe = os.getenv("E2E_LOG_PROBE") or "z" + secrets.token_hex(3)
        headers = {"tenant-id": str(root_admin()["tenant_id"]), "Content-Type": "application/json"}
        bodies = (
            # 值的位置出现非法字符：消息形如 Unexpected token 'z', ..."password":zq12ab}" is not valid JSON
            '{"username":"admin","password":' + probe + "}",
            # 原文换行后以 at 开头：原始堆栈第二行是「    at zq12ab」，只按行筛调用帧会当成调用帧
            '{"username":\n    at ' + probe + "\n}",
        )
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(request("POST", LOGIN, headers=headers, data=body.encode("utf-8")), SYSTEM_ERROR)


if __name__ == "__main__":
    unittest.main()
