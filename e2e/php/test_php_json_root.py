"""登录入口的 JSON 根值与其后内容（php/AGENTS.md 第 13 节「JSON 请求体只解析根值」），经真实 Nginx、FPM。

前十组照独立验收的 Java 对照表逐项断言 HTTP 状态、业务码与文案：Java 9be291b 用 MockMvc 对真实 AuthController.login 与
GlobalExceptionHandler 绑定（project_duibiao/server-family/test/php/770b07a-注册扫码登录独立验收.md）。PHP 770b07a 在
标量后接第二个对象的四组返回 500，这里回归修复后的结果。

其余几组来自 Jackson 2.21.4 的实跑判定（php/tests/fixtures/framework/web/jackson_root/root_probe.tsv，单测
JsonBodyTest 覆盖全部 81 组）：只含 U+0020 及以下字符的字符串是 InvalidFormatException（值为空串）；根层数字之后不是
空白、字面量之后是标识符字符或非 ASCII 时 Jackson 报语法错误，走默认分支按系统异常。
"""

import json
import unittest

from e2e_support import request
from test_auth_login import tenant_headers
from test_system_admin import SYSTEM_ERROR

LOGIN = "/admin-api/system/auth/login"
BODY_MISSING = {"code": 400, "msg": "请求参数类型错误: request body 缺失", "data": None}
TYPE_MISMATCH = {"code": 400, "msg": "请求参数类型错误", "data": None}
BLANK_STRING = {"code": 400, "msg": "请求参数类型错误:", "data": None}

# 独立验收的十组输入与 Java 的结果（HTTP 均为 200）
JAVA_TABLE = [
    ("null", BODY_MISSING),
    ("null {}", BODY_MISSING),
    ("true", TYPE_MISMATCH),
    ("true {}", TYPE_MISMATCH),
    ("7", TYPE_MISMATCH),
    ("7 {}", TYPE_MISMATCH),
    ('"sample"', TYPE_MISMATCH),
    ('"sample" {}', TYPE_MISMATCH),
    ("[]", TYPE_MISMATCH),
    ("[] {}", TYPE_MISMATCH),
]

# Jackson 实跑判定的补充（root_probe.tsv）
JACKSON_EXTRA = [
    ('""', BLANK_STRING),
    ('" " {}', BLANK_STRING),
    ("false]", TYPE_MISMATCH),
    ("null{}", BODY_MISSING),
    ("-1.5e3\t{}", TYPE_MISMATCH),
    ("7{}", SYSTEM_ERROR),
    ("01 {}", SYSTEM_ERROR),
    ("truex", SYSTEM_ERROR),
    ("true中", SYSTEM_ERROR),
]


def field_mismatch(field):
    return {"code": 400, "msg": f"请求参数类型错误:{field}", "data": None}


# 容器类型错误与语法错误的先后（复核 36a646b 的旧差异）：Jackson 逐个记号绑定，根是数组、或成员的值以 { [ 开始而目标
# 类型不收时，在这个起始记号上就报 MismatchedInputException，不再往后读；之后才遇到的语法错误不报。Java 9be291b 用
# MockMvc 对真实 AuthController.login 与 GlobalExceptionHandler 实跑（output/php-json-container.r1/java.json）
JAVA_CONTAINER = [
    ("[", TYPE_MISMATCH),
    ('["sample"', TYPE_MISMATCH),
    ("[{}", TYPE_MISMATCH),
    ("[]]", TYPE_MISMATCH),
    ('["sample"]', TYPE_MISMATCH),
    ("[{}]", TYPE_MISMATCH),
    ('{"username":[]', field_mismatch("username")),
    ('{"username":["a"]', field_mismatch("username")),
    ('{"username":{}', field_mismatch("username")),
    ('{"username":[],"password":"x"', field_mismatch("username")),
    ('{"username":[1,', field_mismatch("username")),
    ('{"username":"a","password":[', field_mismatch("password")),
    ('{"username":[]}', field_mismatch("username")),
    ('{"username":{}}', field_mismatch("username")),
    ('{"username":"a"', SYSTEM_ERROR),
    ("{", SYSTEM_ERROR),
]

# 成员转换按请求体里的先后（独立验收 f12cbfe：Java 9be291b8 MockMvc 对同一组值只换成员顺序，报的首个字段随之变化）
JAVA_MEMBER_ORDER = [
    ('{"username":["user"],"password":{"value":"example"}}', field_mismatch("username")),
    ('{"password":{"value":"example"},"username":["user"]}', field_mismatch("password")),
]


def post(text):
    status, headers, payload = request("POST", LOGIN, headers={**tenant_headers(), "Content-Type": "application/json"},
                                       data=text.encode("utf-8"), raw=True)
    return status, headers.get("Content-Type", ""), payload


class LoginJsonRootTest(unittest.TestCase):
    maxDiff = None

    def check(self, cases):
        for text, expected in cases:
            with self.subTest(body=text):
                status, content_type, payload = post(text)
                self.assertEqual(status, 200)
                self.assertTrue(content_type.startswith("application/json"), content_type)
                self.assertEqual(json.loads(payload.decode("utf-8")), expected)

    def test_ten_inputs_match_java(self):
        self.check(JAVA_TABLE)

    def test_jackson_probe_extras(self):
        self.check(JACKSON_EXTRA)

    def test_container_mismatch_before_syntax_error(self):
        self.check(JAVA_CONTAINER)

    def test_first_conversion_error_follows_member_order(self):
        self.check(JAVA_MEMBER_ORDER)


if __name__ == "__main__":
    unittest.main()
