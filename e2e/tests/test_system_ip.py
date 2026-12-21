"""System 地区与 IP 的 HTTP E2E：/admin-api/system/area/tree、/admin-api/system/area/get-by-ip。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：AreaController（只要求登录）、AreaNodeRespVO（字段 id、
name、children，叶子节点 children 为空数组）、AreaUtils#format（自下而上空格连接，父节点为中国或全球时停止）、
IPUtils#getAreaId（String#trim 后经 ip2region 2.7.0 Searcher 查询，异常落入系统异常）。数据是同一份 area.csv 与
ip2region.xdb；IP 输入的逐条 Java 结果由各端 IP 单元测试 对照，这里只选几类代表。
"""

import unittest

from e2e_support import create_tenant, request
from test_auth_login import UNAUTHORIZED, tenant_headers
from test_system_admin import SYSTEM_ERROR, api, error, granted_user, login_token, ok, tag


def walk(nodes):
    for node in nodes:
        yield node
        yield from walk(node["children"])


class AreaTest(unittest.TestCase):
    maxDiff = None

    def test_tree(self):
        body = api("GET", "/system/area/tree")
        self.assertEqual(body["code"], 0, body)
        provinces = body["data"]
        self.assertEqual(len(provinces), 34)
        self.assertEqual([node["name"] for node in provinces[-3:]], ["台湾省", "香港特别行政区", "澳门特别行政区"])
        beijing = provinces[0]
        self.assertEqual((beijing["id"], beijing["name"]), (110000, "北京市"))
        city = beijing["children"][0]
        self.assertEqual((city["id"], city["name"], len(city["children"])), (110100, "北京市", 16))
        self.assertEqual(city["children"][0], {"id": 110101, "name": "东城区", "children": []})
        nodes = list(walk(provinces))
        self.assertEqual(len(nodes), 3798)
        self.assertTrue(all(list(node) == ["id", "name", "children"] for node in nodes))

    def test_get_by_ip(self):
        cases = {
            "114.114.114.114": "江苏省 南京市",
            "223.5.5.5": "浙江省 杭州市",
            "8.8.8.8": "美国",
            "42.75.235.45": "中国",
            "127.0.0.1": "全球",
            # String#trim 只去掉不大于 U+0020 的字符；Integer#parseInt 接受全角、阿拉伯-印度数字与符号
            " 114.114.114.114\t": "江苏省 南京市",
            "１.２.３.４": "美国",
            "+1.2.3.4": "美国",
            "-1.2.3.4": "全球",
            "127.0.0.1...": "全球",
        }
        for ip, name in cases.items():
            self.assertEqual(api("GET", "/system/area/get-by-ip", query={"ip": ip}), ok(name), ip)
        # 不合法（含 IPv6、U+00A0 包裹、空串）由 ip2region 抛异常，按系统异常
        for ip in ("abc", "1.2.3.256", "127.0.1", "::1", "\u00a0127.0.0.1", "", "127..0.1"):
            self.assertEqual(api("GET", "/system/area/get-by-ip", query={"ip": ip}), SYSTEM_ERROR, ip)
        self.assertEqual(api("GET", "/system/area/get-by-ip"), error(400, "请求参数缺失:ip"))

    def test_login_only(self):
        tenant = create_tenant("e2e-area-" + tag())
        _, _, username, password = granted_user(tenant, [])
        token = login_token(tenant, username, password)
        self.assertEqual(api("GET", "/system/area/get-by-ip", token=token, tenant_id=tenant,
                             query={"ip": "8.8.8.8"}), ok("美国"))
        self.assertEqual(len(api("GET", "/system/area/tree", token=token, tenant_id=tenant)["data"]), 34)
        self.assertEqual(request("GET", "/admin-api/system/area/tree"), UNAUTHORIZED)
        self.assertEqual(request("GET", "/admin-api/system/area/get-by-ip?ip=8.8.8.8"), UNAUTHORIZED)
        # Java AppAreaController 的 @PermitAll 不免除 TenantSecurityWebFilter 的租户检查。
        with self.subTest(app="anonymous-with-tenant"):
            tree = request("GET", "/app-api/system/area/tree", headers=tenant_headers(tenant))
            self.assertEqual(tree["code"], 0, tree)
            self.assertEqual(len(tree["data"]), 34)
        with self.subTest(app="missing-tenant"):
            self.assertEqual(request("GET", "/app-api/system/area/tree"),
                             error(400, "请求的租户标识未传递，请进行排查"))


if __name__ == "__main__":
    unittest.main()
