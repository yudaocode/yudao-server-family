"""六端公共接口文档。用 --only test_openapi --server-env YUDAO_OPENAPI_ENABLE=true 运行。"""

import unittest

from e2e_support import request, server_env


@unittest.skipUnless("YUDAO_OPENAPI_ENABLE" in server_env(), "仅显式开关组")
class OpenApiTest(unittest.TestCase):
    def test_document(self):
        if server_env()["YUDAO_OPENAPI_ENABLE"] == "false":
            status, _, body = request("GET", "/v3/api-docs", raw=True)
            self.assertNotIn(b'"paths"', body)
            self.assertIn(status, (200, 401, 403, 404))
            return

        spec = request("GET", "/v3/api-docs")
        paths = spec["paths"]
        self.assertNotIn("/v3/api-docs", paths)
        prefix = spec.get("basePath", "").rstrip("/")
        paths = {prefix + key: value for key, value in paths.items()}
        login = paths["/admin-api/system/auth/login"]["post"]
        tenant = paths["/admin-api/system/tenant/get-id-by-name"]["get"]
        permission = paths["/admin-api/system/auth/get-permission-info"]["get"]
        self.assertIn("get", paths["/admin-api/infra/config/page"])
        self.assertIn("post", paths["/admin-api/system/captcha/get"])
        self.assertFalse(login.get("security", spec.get("security")))
        self.assertTrue(permission.get("security", spec.get("security")))
        self.assertIn(("name", "query"), [(p.get("name"), p.get("in")) for p in tenant.get("parameters", [])])
        if spec.get("swagger") == "2.0":
            self.assertIn("body", [p.get("in") for p in login["parameters"]])
        else:
            self.assertTrue(spec["openapi"].startswith("3."))
            self.assertIn("application/json", login["requestBody"]["content"])
