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


@unittest.skipUnless(server_env().get("YUDAO_OPENAPI_ENABLE") == "true", "仅开启接口文档的一组")
class OpenApiSchemaTest(unittest.TestCase):
    """参数、请求与响应的结构。字段来自 Java 9be291b8 的 VO，分页等查询对象按 springdoc.default-flat-param-object 平铺。"""

    @classmethod
    def setUpClass(cls):
        cls.spec = request("GET", "/v3/api-docs")

    def resolve(self, ref):
        self.assertTrue(ref.startswith("#/"), ref)
        node = self.spec
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            self.assertIn(part, node, "引用没有对应的结构：" + ref)
            node = node[part]
        return node

    def variants(self, schema):
        """展开引用与组合（可空的引用在 3.1 里写成 oneOf / anyOf），返回各个具体结构。"""
        if "$ref" in schema:
            return self.variants(self.resolve(schema["$ref"]))
        found = [schema]
        for key in ("allOf", "oneOf", "anyOf"):
            for item in schema.get(key, []):
                found += self.variants(item)
        return found

    def properties(self, schema):
        fields = {}
        for item in self.variants(schema):
            fields.update(item.get("properties", {}))
        return fields

    def required(self, schema):
        return {name for item in self.variants(schema) for name in item.get("required", [])}

    def items(self, schema):
        found = [item["items"] for item in self.variants(schema) if "items" in item]
        self.assertEqual(1, len(found), "不是数组：%s" % schema)
        return found[0]

    def operation(self, method, path):
        return self.spec["paths"]["/admin-api" + path][method]

    def query(self, method, path):
        return {p["name"]: p for p in self.operation(method, path).get("parameters", []) if p["in"] == "query"}

    def body(self, method, path):
        return self.operation(method, path)["requestBody"]["content"]["application/json"]["schema"]

    def data(self, method, path):
        """统一响应里 data 的结构。"""
        content = self.operation(method, path)["responses"]["200"].get("content", {})
        media = content.get("application/json") or content.get("*/*")
        self.assertIsNotNone(media, "%s %s 没有写明响应" % (method, path))
        result = self.properties(media["schema"])
        self.assertLessEqual({"code", "msg", "data"}, set(result), path)
        return result["data"]

    def assert_fields(self, expected, schema):
        self.assertLessEqual(expected, set(self.properties(schema)))

    def test_operations_and_references(self):
        """每个接口有分组、说明和成功响应，文档里的引用都能找到。"""
        def check(node):
            if isinstance(node, dict):
                if isinstance(node.get("$ref"), str):
                    self.resolve(node["$ref"])
                for item in node.values():
                    check(item)
            elif isinstance(node, list):
                for item in node:
                    check(item)

        check(self.spec)
        missing = []
        for path, item in self.spec["paths"].items():
            if not path.startswith("/admin-api/"):
                continue
            for method in ("get", "post", "put", "delete"):
                if method in item:
                    operation = item[method]
                    if not (operation.get("tags") and operation.get("summary") and "200" in operation["responses"]):
                        missing.append(method + " " + path)
        self.assertEqual([], missing)

    def test_login_response(self):
        """AuthLoginRespVO。"""
        self.assert_fields({"userId", "accessToken", "refreshToken", "expiresTime"}, self.data("post", "/system/auth/login"))

    def test_single_table(self):
        """单表：ConfigPageReqVO、ConfigSaveReqVO、ConfigRespVO。"""
        fields = {"id", "category", "name", "key", "value", "type", "visible", "remark", "createTime"}
        query = self.query("get", "/infra/config/page")
        self.assertLessEqual({"pageNo", "pageSize", "name", "key", "type", "createTime"}, set(query))
        self.assertFalse(query["name"].get("required", False))
        page = self.data("get", "/infra/config/page")
        self.assert_fields({"list", "total"}, page)
        self.assert_fields(fields, self.items(self.properties(page)["list"]))
        self.assertTrue(self.query("get", "/infra/config/get")["id"]["required"])
        self.assert_fields(fields, self.data("get", "/infra/config/get"))
        for method, path in (("post", "/infra/config/create"), ("put", "/infra/config/update")):
            body = self.body(method, path)
            self.assert_fields(fields - {"type", "createTime"}, body)
            self.assertLessEqual({"category", "name", "key", "value", "visible"}, self.required(body), path)
        self.assertIn("id", self.query("delete", "/infra/config/delete"))
        self.assertIn("ids", self.query("delete", "/infra/config/delete-list"))

    def test_tree_table(self):
        """树表：DeptListReqVO、DeptSaveReqVO、DeptRespVO，列表不分页。"""
        fields = {"id", "name", "parentId", "sort", "leaderUserId", "phone", "email", "status"}
        query = self.query("get", "/system/dept/list")
        self.assertLessEqual({"name", "status"}, set(query))
        self.assertNotIn("pageNo", query)
        self.assert_fields(fields | {"createTime"}, self.items(self.data("get", "/system/dept/list")))
        self.assert_fields(fields | {"createTime"}, self.data("get", "/system/dept/get"))
        self.assert_fields(fields, self.body("post", "/system/dept/create"))

    def test_master_and_children(self):
        """主从结构：CodegenUpdateReqVO、CodegenDetailRespVO 内嵌表与字段列表。"""
        for schema in (self.body("put", "/infra/codegen/update"), self.data("get", "/infra/codegen/detail")):
            parts = self.properties(schema)
            self.assertLessEqual({"table", "columns"}, set(parts))
            self.assert_fields({"id", "tableName", "className", "templateType", "masterTableId", "subJoinColumnId", "treeParentColumnId"},
                               parts["table"])
            self.assert_fields({"id", "columnName", "javaType", "javaField", "htmlType"}, self.items(parts["columns"]))
