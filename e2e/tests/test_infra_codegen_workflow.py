"""代码生成的 HTTP E2E：只经 HTTP 驱动真实服务（本轮专用 MySQL 或 PostgreSQL）。

链路：建探测表 → 数据库表列表（排除系统表与视图）→ 导入（字段推导与 Java 实测结果逐项对照）→ 分页 →
修改生成配置（字符串布尔、未知字段）→ 预览 → 下载 zip（条目与预览一致）→ 主子表预览 → 同步 → 删除。

断言来源（Java 基线 9be291b8）：CodegenController、CodegenServiceImpl、CodegenBuilder、CodegenEngine、
DatabaseTableServiceImpl；字段推导期望取自 support/fixtures/ 下的
codegen_mysql_meta.json / codegen_postgres_meta.json（Java 读取同一批 MySQL 8.4 / PostgreSQL 17 表的实际结果）。
"""

import io
import unittest

from codegen_fixtures import PreviewAssertions
import zipfile

from codegen_fixtures import PROBE_DDL, PROBE_DDL_POSTGRES, PROBE_DDL_SQLSERVER, fixture, setup_probes
from e2e_support import is_postgres, is_sqlserver, request, root_admin, run_sql
from support.workflow_fixtures import ok
from test_auth_login import login

_COMPARED = ["columnName", "dataType", "columnComment", "nullable", "ordinalPosition", "javaType", "javaField",
             "createOperation", "updateOperation", "listOperation", "listOperationCondition",
             "listOperationResult", "htmlType"]


# 共用探测表定义与 PG 类型，独立表名避免重复导入或删除其它测试的数据。
_TABLES = ("flow_types", "flow_nopk", "flow_multipk", "flow_nocomment")


def drop_tables():
    run_sql("DROP VIEW IF EXISTS flow_view; "
            + " ".join(f"DROP TABLE IF EXISTS {name};" for name in _TABLES))


class CodegenTest(PreviewAssertions, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        token = ok(login())["accessToken"]
        cls.headers = {"tenant-id": root_admin()["tenant_id"], "Authorization": "Bearer " + token}
        setup_probes()
        cls.expected = {name.replace("probe_", "flow_"): item for name, item in fixture().items()}
        drop_tables()
        ddl = PROBE_DDL_POSTGRES if is_postgres() else PROBE_DDL
        if is_sqlserver():
            ddl = PROBE_DDL_SQLSERVER
        statements = [sql.replace("probe_", "flow_") for sql in ddl
                      if any(name in sql for name in ("probe_types", "probe_nopk", "probe_multipk", "probe_nocomment", "probe_view"))
                      and "probe_mview" not in sql]
        run_sql(";\n".join(statements) + ";", rewrite=False)

    @classmethod
    def tearDownClass(cls):
        drop_tables()

    def get(self, path):
        return request("GET", path, headers=self.headers)

    def send(self, method, path, body=None):
        return request(method, path, headers=self.headers, body=body)

    def detail(self, table_id):
        return ok(self.get(f"/admin-api/infra/codegen/detail?tableId={table_id}"))

    def assert_columns(self, name, columns, first_is_primary=False):
        expected = self.expected[name]["columns"]
        self.assertEqual(len(columns), len(expected), name)
        for index, (e, a) in enumerate(zip(expected, columns)):
            for key in _COMPARED:
                self.assertEqual(a[key], e[key], f"{name}.{e['columnName']} {key}")
            self.assertEqual(a["primaryKey"], e["primaryKey"] or (first_is_primary and index == 0))
            self.assertEqual(a["example"] is not None, e["exampleSet"], f"{name}.{e['columnName']} example")

    def test_codegen_flow(self):
        # 数据库表列表：排除工作流前缀、带 $ 的表与视图，按表名排序
        tables = ok(self.get("/admin-api/infra/codegen/db/table/list?dataSourceConfigId=0"))
        names = [t["name"] for t in tables]
        self.assertEqual(names, sorted(names))
        for name in ("flow_types", "flow_nopk", "flow_multipk", "flow_nocomment"):
            self.assertIn(name, names)
        for name in ("act_e2e_cg", "e2e_cg$x", "flow_view"):
            self.assertNotIn(name, names)
        self.assertEqual(next(t for t in tables if t["name"] == "flow_nopk")["comment"], "无主键\t两行")

        # 导入校验与事务回滚
        create = "/admin-api/infra/codegen/create-list"
        body = self.send("POST", create, {"dataSourceConfigId": 0, "tableNames": ["flow_multipk", "flow_nocomment"]})
        self.assertEqual((body["code"], body["msg"]), (1001004008, "数据库的表注释未填写"))
        self.assertEqual(run_sql("SELECT COUNT(*) FROM infra_codegen_table WHERE table_name = 'flow_multipk'"), [["0"]])

        ids = ok(self.send("POST", create, {"dataSourceConfigId": 0,
                                            "tableNames": ["flow_types", "flow_nopk", "flow_multipk"]}))
        types_id, nopk_id, multipk_id = (int(value) for value in ids)
        body = self.send("POST", create, {"dataSourceConfigId": 0, "tableNames": ["flow_types"]})
        self.assertEqual((body["code"], body["msg"]), (1001004002, "表定义已经存在"))

        types = self.detail(types_id)
        self.assertEqual((types["table"]["moduleName"], types["table"]["businessName"], types["table"]["className"],
                          types["table"]["classComment"], types["table"]["author"], types["table"]["frontType"]),
                         ("flow", "types", "Types", "类型探测", root_admin()["username"], 20))
        self.assert_columns("flow_types", types["columns"])
        nopk = self.detail(nopk_id)
        self.assert_columns("flow_nopk", nopk["columns"], first_is_primary=True)
        self.assert_columns("flow_multipk", self.detail(multipk_id)["columns"])
        self.assertEqual(self.detail(99999999), {"table": None, "columns": []})

        page = ok(self.get("/admin-api/infra/codegen/table/page?pageNo=1&pageSize=10&tableName=flow_"))
        self.assertEqual(page["total"], 3)

        # 修改生成配置：管理后台必须有上级菜单；勾选框提交字符串布尔；未知字段忽略
        table = dict(types["table"], isParentMenuIdValid=True, genPath="/")
        columns = [dict(c) for c in types["columns"]]
        body = self.send("PUT", "/admin-api/infra/codegen/update", {"table": table, "columns": columns})
        self.assertEqual(body["code"], 400)
        self.assertTrue(body["msg"].startswith("请求参数不正确:上级菜单不能为空"), body)
        table["parentMenuId"] = 2
        columns[1].update(listOperation="false", htmlType="select", dictType="common_status")
        self.assertTrue(ok(self.send("PUT", "/admin-api/infra/codegen/update", {"table": table, "columns": columns})))
        updated = self.detail(types_id)
        self.assertEqual((updated["table"]["parentMenuId"], updated["columns"][1]["listOperation"],
                          updated["columns"][1]["htmlType"], updated["columns"][1]["dictType"]),
                         (2, False, "select", "common_status"))

        # 预览与下载
        files = ok(self.get(f"/admin-api/infra/codegen/preview?tableId={types_id}"))
        self.assert_preview_files(files, "flow_types", "flow", "types", "Types")
        self.assertEqual(files[-1]["filePath"], "yudao-ui-admin-vue3/src/api/flow/types/index.ts")
        sql = next(f["code"] for f in files if f["filePath"] == "sql/sql.sql")
        # 菜单 SQL 按主库类型分支
        if is_postgres():
            self.assertIn("v_parent_id := lastval();", sql)
        elif is_sqlserver():
            self.assertIn("SET @parentId = SCOPE_IDENTITY();", sql)
        else:
            self.assertIn("SELECT @parentId := LAST_INSERT_ID();", sql)
        self.assertIn("'flow:types:query'", sql)
        status, headers, payload = request("GET", f"/admin-api/infra/codegen/download?tableId={types_id}",
                                           headers=self.headers, raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "application/zip")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Content-Disposition"],
                         "attachment;filename=\"codegen.zip\";filename*=UTF-8''codegen.zip")
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos = archive.infolist()
            self.assertEqual([i.filename for i in infos], [f["filePath"] for f in files])
            for info, file in zip(infos, files):
                self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
                self.assertEqual(archive.read(info).decode("utf-8"), file["code"])
        body = self.get("/admin-api/infra/codegen/download?tableId=99999999")
        self.assertEqual((body["code"], body["msg"]), (1001004004, "表定义不存在"))

        # 主子表：flow_types 作为标准主表，flow_nopk 以 sort 字段关联
        table["templateType"] = 10
        self.assertTrue(ok(self.send("PUT", "/admin-api/infra/codegen/update", {"table": table, "columns": columns})))
        body = self.get(f"/admin-api/infra/codegen/preview?tableId={types_id}")
        self.assertEqual((body["code"], body["msg"]), (1001004012, "主表生成代码失败，原因：它没有子表"))
        sub = dict(nopk["table"], templateType=15, parentMenuId=2, masterTableId=types_id,
                   subJoinColumnId=nopk["columns"][1]["id"], subJoinMany="true")
        self.assertTrue(ok(self.send("PUT", "/admin-api/infra/codegen/update", {"table": sub, "columns": nopk["columns"]})))
        master_files = ok(self.get(f"/admin-api/infra/codegen/preview?tableId={types_id}"))
        paths = [f["filePath"] for f in master_files]
        self.assertIn("yudao-ui-admin-vue3/src/views/flow/types/components/NopkForm.vue", paths)
        # 子表可能在独立 DO 或主表的仓储文件内。按后端生成物中的物理表名核验。
        backend = master_files[:paths.index("sql/sql.sql")]
        self.assertTrue(any("flow_nopk" in f["code"] for f in backend), paths)
        if paths[0].endswith(".java"):
            self.assertTrue(any(p.endswith("/dal/dataobject/types/NopkDO.java") for p in paths), paths)

        # 同步：建表时排序从 1 开始而比较从 0 开始，所以每次都全量重建字段
        before = {c["id"] for c in self.detail(multipk_id)["columns"]}
        self.assertTrue(ok(self.send("PUT", f"/admin-api/infra/codegen/sync-from-db?tableId={multipk_id}")))
        after = self.detail(multipk_id)["columns"]
        self.assertEqual([c["columnName"] for c in after], ["a", "b"])
        self.assertFalse(before & {c["id"] for c in after})

        # 删除
        self.assertTrue(ok(self.send("DELETE", f"/admin-api/infra/codegen/delete?tableId={multipk_id}")))
        self.assertIsNone(self.detail(multipk_id)["table"])
        self.assertTrue(ok(self.send("DELETE", f"/admin-api/infra/codegen/delete-list?tableIds={types_id},{nopk_id}")))
        self.assertEqual(ok(self.get("/admin-api/infra/codegen/table/page?tableName=flow_"))["total"], 0)
        self.assertEqual(run_sql("SELECT COUNT(*) FROM infra_codegen_column WHERE table_id IN "
                                 f"({types_id},{nopk_id},{multipk_id}) AND deleted = 0"), [["0"]])


if __name__ == "__main__":
    unittest.main()
