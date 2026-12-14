"""PHP 地区接口与 e2e/go/test_system_ip.py 不同或多出的部分（php/AGENTS.md 第 12、13 节）。

- 地区树（/admin-api/system/area/tree）只要求登录：没有任何菜单权限的用户也能取到 34 个省级节点，未登录 401。
- IP 地区名（/admin-api/system/area/get-by-ip）：20 个边界输入逐个对照 Java 结果（与单元测试
  tests/Unit/framework/ip 的 input-001..020 相同，Java 结果见 php/tests/fixtures/framework/ip/java.tsv），
  地区编号 0 为「全球」、166 为「美国」，异常按系统异常；缺少 ip 时「请求参数缺失:ip」，未登录 401。
- 用户 App 地区树（/app-api/system/area/tree）：PHP 登记了（Go 首版不登记，共用用例 test_login_only 断言未登录 401，
  在 run_tests.py 排除）。@PermitAll 不忽略租户：带 tenant-id 时匿名取到与管理端相同的树，不带时 400；管理员令牌
  访问 /app-api 时用户类型不符，403。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：AreaController（没有 @PreAuthorize、@PermitAll）、
AppAreaController（/app-api，@PermitAll）、AreaUtils#format、IPUtils#getAreaId（String#trim 后经 ip2region 2.7.0
Searcher#checkIP 与 Integer#parseInt）、TenantSecurityWebFilter（未传租户编号 400）、TokenAuthenticationFilter
（用户类型不符 AccessDeniedException，按 403）。
"""

import unittest

from e2e_support import create_tenant, request
from test_auth_login import UNAUTHORIZED, tenant_headers
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, api, error, granted_user, login_token, ok, root_token, tag

# input-001..020：(输入, Java 返回的地区名；None 表示 Java 抛异常，按系统异常)
BOUNDARY_INPUTS = [
    (" 127.0.0.1 ", "全球"),
    ("\t127.0.0.1\t", "全球"),
    ("\u00a0127.0.0.1\u00a0", None),  # String#trim 不去掉 U+00A0，parseInt 失败
    ("\u2003127.0.0.1\u2003", None),  # U+2003 同样保留
    ("001.002.003.004", "美国"),
    ("+1.2.3.4", "美国"),
    ("-1.2.3.4", "全球"),  # 负数不拦截，按 long 左移后取低 32 位
    ("1.2.3.-1", "全球"),
    ("1.2.3.256", None),
    ("\u0661.\u0662.\u0663.\u0664", "美国"),  # 阿拉伯-印度数字
    ("\uff11.\uff12.\uff13.\uff14", "美国"),  # 全角数字
    ("127.0.0.1.", "全球"),  # String#split 丢弃末尾的空串
    ("127.0.0.1...", "全球"),
    ("127..0.1", None),
    ("127.0.1", None),
    ("::1", None),
    ("::ffff:127.0.0.1", None),
    ("a.b.c.d", None),
    ("", None),
    ("   ", None),
]


class AreaAccessTest(unittest.TestCase):
    maxDiff = None

    def test_tree_requires_login_only(self):
        tenant = create_tenant("e2e-php-area-" + tag())
        _, _, username, password = granted_user(tenant, [])
        token = login_token(tenant, username, password)
        body = api("GET", "/system/area/tree", token=token, tenant_id=tenant)
        self.assertEqual(body["code"], 0, body)
        self.assertEqual(len(body["data"]), 34)
        self.assertEqual(api("GET", "/system/area/get-by-ip", token=token, tenant_id=tenant,
                             query={"ip": "8.8.8.8"}), ok("美国"))
        self.assertEqual(request("GET", "/admin-api/system/area/tree"), UNAUTHORIZED)
        self.assertEqual(request("GET", "/admin-api/system/area/get-by-ip?ip=8.8.8.8"), UNAUTHORIZED)

    def test_get_by_ip_boundary_inputs(self):
        self.assertEqual(len(BOUNDARY_INPUTS), 20)
        for index, (ip, name) in enumerate(BOUNDARY_INPUTS, 1):
            expected = SYSTEM_ERROR if name is None else ok(name)
            self.assertEqual(api("GET", "/system/area/get-by-ip", query={"ip": ip}), expected,
                             f"input-{index:03d} {ip!r}")
        self.assertEqual(api("GET", "/system/area/get-by-ip"), error(400, "请求参数缺失:ip"))

    def test_app_tree_permit_all(self):
        admin_tree = api("GET", "/system/area/tree")
        self.assertEqual(admin_tree["code"], 0, admin_tree)
        body = request("GET", "/app-api/system/area/tree", headers=tenant_headers())
        self.assertEqual(body, admin_tree)
        self.assertEqual(len(body["data"]), 34)
        self.assertEqual(request("GET", "/app-api/system/area/tree"),
                         error(400, "请求的租户标识未传递，请进行排查"))
        headers = {**tenant_headers(), "Authorization": "Bearer " + root_token()}
        self.assertEqual(request("GET", "/app-api/system/area/tree", headers=headers), FORBIDDEN)


if __name__ == "__main__":
    unittest.main()
