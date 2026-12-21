"""AppTenantController、AppDictDataController 的公开查询和管理端令牌隔离。"""

import unittest

from e2e_support import create_tenant, request, run_sql
from system_admin import FORBIDDEN, error, ok, root_token, tag
from test_auth_login import bearer, tenant_headers


class AppSystemTest(unittest.TestCase):
    def test_tenant_by_website(self):
        site = tag() + ".example"
        name = "e2e-app-" + site
        tenant_id = int(create_tenant(name, website=site))
        path = "/app-api/system/tenant/get-by-website?website="
        self.assertEqual(request("GET", path + site), ok({"id": tenant_id, "name": name}))
        self.assertEqual(request("GET", path + "unknown." + site), ok(None))
        self.assertEqual(request("GET", path + site, headers=bearer(root_token())), FORBIDDEN)

    def test_enabled_dict_data_by_type(self):
        path = "/app-api/system/dict-data/type?type=common_status"
        rows = run_sql("SELECT id, label, value FROM system_dict_data "
                       "WHERE dict_type = 'common_status' AND status = 0 AND deleted = 0 ORDER BY sort;")
        self.assertTrue(rows)
        expected = [{"id": int(key), "label": label, "value": value, "dictType": "common_status"}
                    for key, label, value in rows]
        self.assertEqual(request("GET", path, headers=tenant_headers()), ok(expected))
        self.assertEqual(request("GET", path), error(400, "请求的租户标识未传递，请进行排查"))
        self.assertEqual(request("GET", path, headers=bearer(root_token())), FORBIDDEN)
