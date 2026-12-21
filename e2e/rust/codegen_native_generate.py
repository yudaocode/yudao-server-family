"""代码生成 Rust 原生后端验收第一段：导入探测表、修改生成配置、预览与下载（由 e2e/rust/codegen_native.sh 调用，
文件名不匹配 test_*.py，常规 run.sh 不运行）。

探测表由 run.sh --init-sql-dir e2e/rust/codegen_native 在服务启动前建好。下载的 zip 写到 E2E_OUTPUT_DIR/<表名>.zip，
由 codegen_native_apply.py 接入临时副本编译，再由 codegen_native_crud.py 经 HTTP 读写。PostgreSQL 的
infra_demo_typed（自定义枚举、timestamptz）只核对预览输出 Java 后端，不下载、不接入。infra_demo_alias 先把 price 的
javaField 改成 _1、$price 核对预览输出 Java 后端，再改成撞名的一组（foo_bar、foo__bar 等），重新读取配置后下载。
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
    "infra_demo_plain": {"name": "LIKE", "visit_date": "=", "arrived_at": "BETWEEN"},
    "infra_demo_flag": {"name": "LIKE"},
    "infra_demo_alias": {"title": "LIKE", "status": "="},
    "system_demo_state": {"status": "="},
}
# 标记表只给不导出的逻辑删除列配字典，另外两张表各在一个模块中导出状态标签。
_DICT_COLUMNS = {
    "infra_demo_flag": "deleted",
    "infra_demo_alias": "status",
    "system_demo_state": "status",
}
# 生成配置页改名的 javaField（列名不变）：租户、审计列的引用都要随字段名；别名表的 foo_bar、foo__bar 落到同一个
# Rust 字段名与列枚举名（287f0e5 生成后 E0428），fooBar2 占住 FooBar2
_RENAMES = {
    "infra_demo_flag": {"updater": "changedBy", "update_time": "changedAt", "tenant_id": "workspaceId"},
    "infra_demo_alias": {"title": "foo_bar", "status": "foo__bar", "quantity": "fooBar2", "price": "ordinaryPrice",
                         "remark__text": "remarkText"},
}
# 不能作为 Rust 标识符的 javaField：只核对预览输出 Java 后端，随后改回 _RENAMES 再下载
_INVALID_FIELDS = {"infra_demo_alias": ("price", ["_1", "$price"])}
# 只核对预览：实际列类型（枚举、timestamptz）不是 Rust 能绑定的类型，输出 Java 后端
_JAVA_FALLBACK = {"infra_demo_typed": {"mood": "=", "happened_at": "BETWEEN"}}
_DATE_COLUMNS = {"infra_demo_order": "ship_date", "infra_demo_plain": "visit_date"}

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

    def configure(self, table_id, conditions, renames):
        """按 Java 生成配置页改查询条件与 javaField 后保存，返回保存的表配置与字段。"""
        detail = ok(self.get(f"/admin-api/infra/codegen/detail?tableId={table_id}"))
        table = dict(detail["table"], parentMenuId=2)
        self.assertEqual((table["moduleName"], table["templateType"], table["scene"]), (table["tableName"].split("_")[0], 1, 1))
        columns = []
        for column in detail["columns"]:
            name = column["columnName"]
            if name == _DICT_COLUMNS.get(table["tableName"]):
                column["dictType"] = "common_status"
            condition = conditions.get(name)
            columns.append(dict(column, listOperation=condition is not None, listOperationCondition=condition or "=",
                                javaField=renames.get(name, column["javaField"])))
        self.assertEqual(columns[0]["primaryKey"], True)
        self.assertEqual(columns[0]["javaType"], "Long")
        self.assertTrue(ok(self.send("PUT", "/admin-api/infra/codegen/update", {"table": table, "columns": columns})))
        return table, columns

    def test_generate(self):
        tables = dict(_CONDITIONS, **(_JAVA_FALLBACK if is_postgres() else {}))
        ids = ok(self.send("POST", "/admin-api/infra/codegen/create-list",
                           {"dataSourceConfigId": 0, "tableNames": list(tables)}))
        for table_id, (table_name, conditions) in zip(ids, tables.items()):
            renames = _RENAMES.get(table_name, {})
            if table_name in _INVALID_FIELDS:
                column, invalid = _INVALID_FIELDS[table_name]
                for field in invalid:
                    table, _ = self.configure(table_id, conditions, dict(renames, **{column: field}))
                    self.assert_java_backend(table_id, table)
            table, columns = self.configure(table_id, conditions, renames)
            if renames:
                # 重新打开生成配置：保存的属性名与列名
                saved = ok(self.get(f"/admin-api/infra/codegen/detail?tableId={table_id}"))["columns"]
                saved = {c["columnName"]: c["javaField"] for c in saved}
                self.assertEqual({name: saved[name] for name in renames}, renames)
            business = table["businessName"]
            types = {c["columnName"]: (c["dataType"], c["javaType"]) for c in columns}
            if table_name in _JAVA_FALLBACK:
                self.assert_java_fallback(table_id, table, types)
                continue
            # DATE 列按 Java 推导 LocalDate；布尔 deleted（tinyint(1)、boolean）的元数据为 BIT
            if table_name in _DATE_COLUMNS:
                self.assertEqual(types[_DATE_COLUMNS[table_name]], ("DATE", "LocalDate"))
            if table_name == "infra_demo_flag":
                self.assertEqual(types["deleted"], ("BIT", "Boolean"))
                self.assertEqual([c["columnName"] for c in columns][2:5], ["updater", "update_time", "creator"])

            files = ok(self.get(f"/admin-api/infra/codegen/preview?tableId={table_id}"))
            paths = [f["filePath"] for f in files]
            simple = table["className"]
            module = table["moduleName"]
            self.assertEqual(paths, [f"rust/{module}/src/{business}/{name}" for name in _RUST_FILES] + [
                f"rust/{module}/src/entity/{business}.rs",
                f"rust/{module}/src/error_code_手动操作.rs",
                "sql/sql.sql",
                f"yudao-ui-admin-vue3/src/views/{module}/{business}/index.vue",
                f"yudao-ui-admin-vue3/src/views/{module}/{business}/{simple}Form.vue",
                f"yudao-ui-admin-vue3/src/api/{module}/{business}/index.ts",
            ])
            code = {f["filePath"]: f["code"] for f in files}
            if table_name == "infra_demo_plain":
                # Java Vue3 模板对两个日期控件都输出毫秒格式，等值查询与范围查询另有格式。
                self.assertEqual(types["arrived_at"][1], "LocalDateTime")
                page = code[f"yudao-ui-admin-vue3/src/views/{module}/{business}/index.vue"]
                form = code[f"yudao-ui-admin-vue3/src/views/{module}/{business}/{simple}Form.vue"]
                for field in ("visitDate", "arrivedAt"):
                    self.assertRegex(form, rf'v-model="formData\.{field}"[^>]+value-format="x"')
                self.assertRegex(page, r'v-model="queryParams\.visitDate"[^>]+value-format="YYYY-MM-DD"')
                self.assertRegex(page, r'v-model="queryParams\.arrivedAt"[^>]+value-format="YYYY-MM-DD HH:mm:ss"')
            if table_name in _DICT_COLUMNS:
                handler = code[f"rust/{module}/src/{business}/handler.rs"]
                self.assertEqual("Dicts" in handler, _DICT_COLUMNS[table_name] != "deleted")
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
            if table_name == "infra_demo_alias":
                # 后到的 foo__bar 字段名规范成 foo_bar_2、列枚举名 FooBar3（避开 fooBar2 的 FooBar2），JSON 名与列名不变
                entity = code[f"rust/{module}/src/entity/{business}.rs"]
                for snippet in ('#[sea_orm(column_name = "title")]\n    pub foo_bar: String,',
                                '#[sea_orm(column_name = "status", enum_name = "FooBar3")]\n    pub foo_bar_2: i32,',
                                '#[sea_orm(column_name = "quantity")]\n    pub foo_bar2: Option<i32>,',
                                '#[sea_orm(column_name = "remark__text")]\n    pub remark_text: Option<String>,'):
                    self.assertIn(snippet, entity)
                dto = code[f"rust/{module}/src/{business}/dto.rs"]
                self.assertIn('#[serde(rename = "foo__bar")]\n    pub foo_bar_2: Option<i32>,', dto)
                repo = code[f"rust/{module}/src/{business}/repo.rs"]
                self.assertIn("Column::FooBar.contains(", repo)
                self.assertIn("Column::FooBar3.eq(", repo)
            if table_name == "infra_demo_flag":
                # 租户、审计列的 repo 引用随改名后的字段（列名不变）
                repo = code[f"rust/{module}/src/{business}/repo.rs"]
                for variant in ("WorkspaceId", "ChangedBy", "ChangedAt"):
                    self.assertIn(f"Column::{variant}", repo)
                for stale in ("Column::TenantId", "Column::Updater", "Column::UpdateTime"):
                    self.assertNotIn(stale, repo)
                self.assertIn("not_deleted_bool(Entity)", repo)
            with open(os.path.join(self.output, f"{table_name}.zip"), "wb") as file:
                file.write(payload)

    def assert_java_fallback(self, table_id, table, types):
        """自定义枚举、timestamptz 在元数据里归为 VARCHAR、TIMESTAMP（同 Java），按实际列类型输出 Java 后端。"""
        self.assertEqual((types["mood"], types["happened_at"]), (("VARCHAR", "String"), ("TIMESTAMP", "LocalDateTime")))
        self.assert_java_backend(table_id, table)

    def assert_java_backend(self, table_id, table):
        """预览只有 Java 后端文件（含 ServiceImpl），没有 rust/ 下的文件。"""
        files = ok(self.get(f"/admin-api/infra/codegen/preview?tableId={table_id}"))
        paths = [f["filePath"] for f in files]
        self.assertFalse([p for p in paths if p.startswith("rust/")], paths)
        business, simple = table["businessName"], table["className"]
        self.assertTrue([p for p in paths if p.endswith(f"/service/{business}/{simple}ServiceImpl.java")], paths)
