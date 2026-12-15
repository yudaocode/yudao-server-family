"""代码生成 Rust 原生后端验收第一段：导入探测表、修改生成配置、预览与下载（由 e2e/rust/codegen_native.sh 调用，
文件名不匹配 test_*.py，常规 run.sh 不运行）。

探测表由 run.sh --init-sql-dir e2e/rust/codegen_native 在服务启动前建好。下载的 zip 写到 E2E_OUTPUT_DIR/<表名>.zip，
由 codegen_native_apply.py 接入临时副本编译，再由 codegen_native_crud.py 经 HTTP 读写。
"""

import io
import os
import unittest
import zipfile

from e2e_support import env, is_postgres, request, root_admin
from test_auth_login import login

# 查询条件：其余字段不参与查询（Java 生成配置页可逐列修改）
_CONDITIONS = {
    "infra_demo_order": {"title": "LIKE", "status": "=", "ship_date": "BETWEEN", "amount": ">=", "buyer_id": "=",
                         "create_time": "BETWEEN"},
    "infra_demo_plain": {"name": "LIKE", "visit_date": "="},
}

_RUST_FILES = ["mod.rs", "handler.rs", "dto.rs", "service.rs", "repo.rs"]


def ok(body):
    assert body["code"] == 0, body
    return body["data"]


class CodegenNativeGenerate(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        token = ok(login())["accessToken"]
        cls.headers = {"tenant-id": root_admin()["tenant_id"], "Authorization": "Bearer " + token}
        cls.output = env("E2E_OUTPUT_DIR")

    def get(self, path):
        return request("GET", path, headers=self.headers)

    def send(self, method, path, body=None):
        return request(method, path, headers=self.headers, body=body)

    def test_generate(self):
        ids = ok(self.send("POST", "/admin-api/infra/codegen/create-list",
                           {"dataSourceConfigId": 0, "tableNames": list(_CONDITIONS)}))
        for table_id, (table_name, conditions) in zip(ids, _CONDITIONS.items()):
            detail = ok(self.get(f"/admin-api/infra/codegen/detail?tableId={table_id}"))
            table = dict(detail["table"], parentMenuId=2)
            business = table["businessName"]
            self.assertEqual((table["moduleName"], table["templateType"], table["scene"]), ("infra", 1, 1))
            columns = []
            for column in detail["columns"]:
                condition = conditions.get(column["columnName"])
                columns.append(dict(column, listOperation=condition is not None,
                                    listOperationCondition=condition or "="))
            # 主键与 DATE 列按 Java 推导：Long / LocalDate
            types = {c["columnName"]: (c["dataType"], c["javaType"]) for c in columns}
            date_column = "ship_date" if table_name == "infra_demo_order" else "visit_date"
            self.assertEqual(types[date_column], ("DATE", "LocalDate"))
            self.assertEqual(columns[0]["primaryKey"], True)
            self.assertEqual(columns[0]["javaType"], "Long")
            self.assertTrue(ok(self.send("PUT", "/admin-api/infra/codegen/update", {"table": table, "columns": columns})))

            files = ok(self.get(f"/admin-api/infra/codegen/preview?tableId={table_id}"))
            paths = [f["filePath"] for f in files]
            simple = table["className"]
            self.assertEqual(paths, [f"rust/infra/src/{business}/{name}" for name in _RUST_FILES] + [
                f"rust/infra/src/entity/{business}.rs",
                "rust/infra/src/error_code_手动操作.rs",
                "sql/sql.sql",
                f"yudao-ui-admin-vue3/src/views/infra/{business}/index.vue",
                f"yudao-ui-admin-vue3/src/views/infra/{business}/{simple}Form.vue",
                f"yudao-ui-admin-vue3/src/api/infra/{business}/index.ts",
            ])
            code = {f["filePath"]: f["code"] for f in files}
            sql = code["sql/sql.sql"]
            self.assertIn("v_parent_id := lastval();" if is_postgres() else "SELECT @parentId := LAST_INSERT_ID();", sql)
            self.assertNotIn("$", "".join(code[p] for p in paths if p.startswith("rust/")))

            status, headers, payload = request("GET", f"/admin-api/infra/codegen/download?tableId={table_id}",
                                               headers=self.headers, raw=True)
            self.assertEqual((status, headers["Content-Type"]), (200, "application/zip"))
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                self.assertEqual(archive.namelist(), paths)
                for name in paths:
                    self.assertEqual(archive.read(name).decode("utf-8"), code[name])
            with open(os.path.join(self.output, f"{table_name}.zip"), "wb") as file:
                file.write(payload)
