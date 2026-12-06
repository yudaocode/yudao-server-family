"""登录前租户接口的 HTTP E2E：get-id-by-name、simple-list、get-by-website。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8976509ce2e5efd57f71c51f6abb2a510）：
- TenantController 三个接口都是 @PermitAll + @TenantIgnore：不要求 tenant-id，请求头里的租户不做校验
- getTenantIdByName：TenantMapper#selectByName 只按名字与 deleted = 0 查，不看状态与过期时间；
  返回 success(tenant != null ? tenant.getId() : null)
- getTenantSimpleList：只列开启状态的租户，只填 id、name
- getTenantByWebsite：@Pattern 校验域名；FIND_IN_SET 匹配，禁用的租户返回 null
- GlobalExceptionHandler：缺参「请求参数缺失:name」，校验失败「请求参数不正确:...」，都是 HTTP 200
- NumberSerializer：Long 严格落在 ±9007199254740991 之间输出数字，边界值及以外输出字符串
"""

import secrets
import unittest
import urllib.parse

from e2e_support import create_tenant, request, run_sql, sql_string

PATH = "/admin-api/system/tenant/get-id-by-name"


def by_name(name, headers=None):
    return request("GET", PATH + "?" + urllib.parse.urlencode({"name": name}), headers=headers)


def ok(data):
    return {"code": 0, "msg": "", "data": data}


class GetTenantIdByNameTest(unittest.TestCase):
    maxDiff = None

    def test_found_not_found_and_missing(self):
        name = "e2e 租户 found " + secrets.token_hex(3)
        tenant_id = int(create_tenant(name))
        self.assertEqual(by_name(name), ok(tenant_id))
        self.assertEqual(by_name("e2e not exists " + secrets.token_hex(3)), ok(None))
        self.assertEqual(request("GET", PATH), {"code": 400, "msg": "请求参数缺失:name", "data": None})
        self.assertEqual(request("GET", PATH + "?name="), ok(None))

    def test_expired_disabled_and_soft_deleted(self):
        suffix = secrets.token_hex(3)
        expired = int(create_tenant("e2e 过期 " + suffix, expire="2020-01-01 00:00:00"))
        disabled = int(create_tenant("e2e 停用 " + suffix, status=1))
        create_tenant("e2e 软删 " + suffix, deleted=True)
        # 按名字查询不看状态与过期时间，只排除软删除
        self.assertEqual(by_name("e2e 过期 " + suffix), ok(expired))
        self.assertEqual(by_name("e2e 停用 " + suffix), ok(disabled))
        self.assertEqual(by_name("e2e 软删 " + suffix), ok(None))
        # 已删除的同名租户不影响查到未删除的那一个
        create_tenant("e2e 停用 " + suffix, deleted=True)
        self.assertEqual(by_name("e2e 停用 " + suffix), ok(disabled))

    def test_tenant_header_is_ignored(self):
        name = "e2e tenant header " + secrets.token_hex(3)
        tenant_id = int(create_tenant(name))
        expired = create_tenant("e2e header expired " + secrets.token_hex(3), expire="2020-01-01 00:00:00")
        for headers in ({}, {"tenant-id": "999999"}, {"tenant-id": "not-a-number"}, {"tenant-id": expired}):
            with self.subTest(headers=headers):
                self.assertEqual(by_name(name, headers), ok(tenant_id))

    def test_long_id_boundary(self):
        # 用负编号：显式写入正的大编号会抬高 AUTO_INCREMENT，使同一轮其它用例的自增编号越过安全整数
        suffix = secrets.token_hex(3)
        for tenant_id, name in ((-9007199254740990, "inside"), (-9007199254740991, "boundary")):
            run_sql("DELETE FROM system_tenant WHERE id = %d;" % tenant_id
                    + "INSERT INTO system_tenant (id, name, contact_name, status, package_id, expire_time, "
                    f"account_count) VALUES ({tenant_id}, {sql_string('e2e long ' + name + ' ' + suffix)}, 'e2e', 0, "
                    "0, '2099-01-01 00:00:00', 1);")
        self.assertEqual(by_name("e2e long inside " + suffix), ok(-9007199254740990))
        self.assertEqual(by_name("e2e long boundary " + suffix), ok("-9007199254740991"))


class PreLoginTenantTest(unittest.TestCase):
    maxDiff = None

    def test_simple_list_and_website(self):
        suffix = secrets.token_hex(3)
        website = f"e2e-{suffix}.example:3000"
        name = "e2e-site-" + suffix
        tenant_id = int(create_tenant(name, website="other.example," + website))
        disabled_site = f"e2e-off-{suffix}.example"
        disabled = int(create_tenant("e2e-site-off-" + suffix, status=1, website=disabled_site))
        body = request("GET", "/admin-api/system/tenant/simple-list")
        self.assertEqual(body["code"], 0)
        self.assertIn({"id": tenant_id, "name": name, "contactName": None, "contactMobile": None,
                       "status": None, "websites": None, "packageId": None, "expireTime": None,
                       "accountCount": None, "createTime": None}, body["data"])
        self.assertNotIn(disabled, [item["id"] for item in body["data"]])
        body = request("GET", "/admin-api/system/tenant/get-by-website?website=" + website)
        self.assertEqual(body["data"]["id"], tenant_id)
        self.assertEqual(body["data"]["name"], name)
        self.assertEqual(request("GET", "/admin-api/system/tenant/get-by-website?website=" + disabled_site), ok(None))
        self.assertEqual(request("GET", "/admin-api/system/tenant/get-by-website?website=nobody.example"), ok(None))
        self.assertEqual(request("GET", "/admin-api/system/tenant/get-by-website?website=http://x"),
                         {"code": 400, "msg": "请求参数不正确:网站域名格式不正确", "data": None})
        # Java 正则的 \d 只认 ASCII 数字：全角端口号「８０」不合法
        self.assertEqual(request("GET", "/admin-api/system/tenant/get-by-website?website="
                                 + urllib.parse.quote(f"e2e-{suffix}.example:" + chr(0xFF18) + chr(0xFF10))),
                         {"code": 400, "msg": "请求参数不正确:网站域名格式不正确", "data": None})
        self.assertEqual(request("GET", "/admin-api/system/tenant/get-by-website"),
                         {"code": 400, "msg": "请求参数缺失:website", "data": None})


if __name__ == "__main__":
    unittest.main()
