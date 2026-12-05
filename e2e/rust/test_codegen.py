"""代码生成的 HTTP E2E：只经 HTTP 驱动真实服务（本轮专用 MySQL）。

链路：建探测表 → 数据库表列表（排除系统表与视图）→ 导入（字段推导与 Java 实测结果逐项对照）→ 分页 →
修改生成配置（字符串布尔、未知字段）→ 预览 → 下载 zip（条目与预览一致）→ 主子表预览 → 同步 → 删除。

断言来源（Java 基线 9be291b8）：CodegenController、CodegenServiceImpl、CodegenBuilder、CodegenEngine、
DatabaseTableServiceImpl；字段推导期望取自 rust/crates/yudao-server/tests/fixtures/codegen_mysql_meta.json
（Java 读取同一批 MySQL 8.4 表的实际结果）。
"""

import io
import json
import os
import unittest
import zipfile

from e2e_support import request, root_admin, run_sql
from test_auth_login import login

_FIXTURE = os.path.join(os.path.dirname(__file__), "..", "..", "rust", "crates", "yudao-server", "tests",
                        "fixtures", "codegen_mysql_meta.json")

_TABLES = ["probe_types", "probe_nopk", "probe_multipk", "probe_nocomment", "act_e2e_cg", "e2e_cg$x"]

_DDL = """
CREATE TABLE probe_types (
  id bigint NOT NULL AUTO_INCREMENT COMMENT '编号',
  c_int int NOT NULL COMMENT '整数',
  c_int_unsigned int unsigned NULL COMMENT '无符号整数',
  c_mediumint mediumint NULL COMMENT '中整数',
  c_smallint smallint NULL COMMENT '小整数',
  c_tinyint tinyint NOT NULL DEFAULT 0 COMMENT '状态',
  c_tinyint1 tinyint(1) NULL COMMENT '布尔小整数',
  c_bool bool NULL COMMENT '布尔',
  c_bit1 bit(1) NOT NULL DEFAULT b'0' COMMENT '是否',
  c_bit8 bit(8) NULL COMMENT '位串',
  c_dec102 decimal(10,2) NULL COMMENT '金额 price',
  c_dec100 decimal(10,0) NULL COMMENT '十位',
  c_dec50 decimal(5,0) NULL COMMENT '五位',
  c_dec40 decimal(4,0) NULL COMMENT '四位',
  c_dec190 decimal(19,0) NULL COMMENT '十九位',
  c_num123 numeric(12,3) NULL COMMENT '数值',
  c_float float NULL COMMENT '单精度',
  c_double double NULL COMMENT '双精度',
  c_char char(10) NULL COMMENT '定长',
  c_varchar varchar(255) NOT NULL DEFAULT '' COMMENT '名字 "双引号" ''单引号''',
  c_tinytext tinytext NULL COMMENT '短文本',
  c_text text NULL COMMENT '内容 content',
  c_mediumtext mediumtext NULL COMMENT '中文本',
  c_longtext longtext NULL COMMENT '长文本',
  c_json json NULL COMMENT 'JSON',
  c_enum enum('a','b') NULL COMMENT '枚举 type',
  c_set set('x','y') NULL COMMENT '集合',
  c_date date NULL COMMENT '日期',
  c_datetime datetime NOT NULL COMMENT '创建时间',
  c_datetime3 datetime(3) NULL COMMENT '毫秒时间',
  c_timestamp timestamp NULL COMMENT '时间戳',
  c_time time NULL COMMENT '时刻',
  c_year year NULL COMMENT '年份',
  c_binary binary(16) NULL COMMENT '二进制',
  c_varbinary varbinary(32) NULL COMMENT '变长二进制',
  c_tinyblob tinyblob NULL COMMENT '小块',
  c_blob blob NULL COMMENT '块',
  c_mediumblob mediumblob NULL COMMENT '中块',
  c_longblob longblob NULL COMMENT '长块',
  USER_ID bigint NULL COMMENT '用户编号',
  userName varchar(30) NULL COMMENT '用户名',
  avatar_url varchar(255) NULL COMMENT '头像地址',
  cancel_reason varchar(255) NULL COMMENT '原因',
  memo varchar(255) NULL COMMENT '备注 memo',
  creator varchar(64) NULL DEFAULT '' COMMENT '创建者',
  create_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updater varchar(64) NULL DEFAULT '' COMMENT '更新者',
  update_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  deleted bit(1) NOT NULL DEFAULT b'0' COMMENT '是否删除',
  tenant_id bigint NOT NULL DEFAULT 0 COMMENT '租户编号',
  PRIMARY KEY (id)
) COMMENT = '类型探测表';
CREATE TABLE probe_nopk (name varchar(20) NOT NULL COMMENT '名称', sort int NULL COMMENT '排序') COMMENT = '无主键\\r\\n两行';
CREATE TABLE probe_multipk (a int NOT NULL COMMENT 'A', b int NOT NULL COMMENT 'B', PRIMARY KEY (a, b)) COMMENT = '联合主键';
CREATE TABLE probe_nocomment (id bigint NOT NULL PRIMARY KEY COMMENT '编号');
CREATE TABLE act_e2e_cg (id int PRIMARY KEY COMMENT 'x') COMMENT = '工作流';
CREATE TABLE `e2e_cg$x` (id int PRIMARY KEY COMMENT 'x') COMMENT = 'dollar';
CREATE VIEW probe_view AS SELECT id FROM probe_types;
"""

_COMPARED = ["columnName", "dataType", "columnComment", "nullable", "ordinalPosition", "javaType", "javaField",
             "createOperation", "updateOperation", "listOperation", "listOperationCondition",
             "listOperationResult", "htmlType"]


def ok(body):
    assert body["code"] == 0, body
    return body["data"]


def drop_tables():
    run_sql("DROP VIEW IF EXISTS probe_view; "
            + " ".join(f"DROP TABLE IF EXISTS `{name}`;" for name in _TABLES))


class CodegenTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        token = ok(login())["accessToken"]
        cls.headers = {"tenant-id": root_admin()["tenant_id"], "Authorization": "Bearer " + token}
        with open(_FIXTURE, encoding="utf-8") as file:
            cls.expected = {table["name"]: table for table in json.load(file)}
        drop_tables()
        run_sql(_DDL)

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
        for name in ("probe_types", "probe_nopk", "probe_multipk", "probe_nocomment"):
            self.assertIn(name, names)
        for name in ("act_e2e_cg", "e2e_cg$x", "probe_view"):
            self.assertNotIn(name, names)
        self.assertEqual(next(t for t in tables if t["name"] == "probe_nopk")["comment"], "无主键\t两行")

        # 导入校验与事务回滚
        create = "/admin-api/infra/codegen/create-list"
        body = self.send("POST", create, {"dataSourceConfigId": 0, "tableNames": ["probe_multipk", "probe_nocomment"]})
        self.assertEqual((body["code"], body["msg"]), (1001004008, "数据库的表注释未填写"))
        self.assertEqual(run_sql("SELECT COUNT(*) FROM infra_codegen_table WHERE table_name = 'probe_multipk'"), [["0"]])

        ids = ok(self.send("POST", create, {"dataSourceConfigId": 0,
                                            "tableNames": ["probe_types", "probe_nopk", "probe_multipk"]}))
        types_id, nopk_id, multipk_id = (int(value) for value in ids)
        body = self.send("POST", create, {"dataSourceConfigId": 0, "tableNames": ["probe_types"]})
        self.assertEqual((body["code"], body["msg"]), (1001004002, "表定义已经存在"))

        types = self.detail(types_id)
        self.assertEqual((types["table"]["moduleName"], types["table"]["businessName"], types["table"]["className"],
                          types["table"]["classComment"], types["table"]["author"], types["table"]["frontType"]),
                         ("probe", "types", "Types", "类型探测", root_admin()["username"], 20))
        self.assert_columns("probe_types", types["columns"])
        nopk = self.detail(nopk_id)
        self.assert_columns("probe_nopk", nopk["columns"], first_is_primary=True)
        self.assert_columns("probe_multipk", self.detail(multipk_id)["columns"])
        self.assertEqual(self.detail(99999999), {"table": None, "columns": []})

        page = ok(self.get("/admin-api/infra/codegen/table/page?pageNo=1&pageSize=10&tableName=probe_"))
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
        self.assertEqual(len(files), 14)
        self.assertEqual(files[-1]["filePath"], "yudao-ui-admin-vue3/src/api/probe/types/index.ts")
        sql = next(f["code"] for f in files if f["filePath"] == "sql/sql.sql")
        self.assertIn("SELECT @parentId := LAST_INSERT_ID();", sql)
        self.assertIn("'probe:types:query'", sql)
        status, headers, payload = request("GET", f"/admin-api/infra/codegen/download?tableId={types_id}",
                                           headers=self.headers, raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/zip")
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

        # 主子表：probe_types 作为标准主表，probe_nopk 以 sort 字段关联
        table["templateType"] = 10
        self.assertTrue(ok(self.send("PUT", "/admin-api/infra/codegen/update", {"table": table, "columns": columns})))
        body = self.get(f"/admin-api/infra/codegen/preview?tableId={types_id}")
        self.assertEqual((body["code"], body["msg"]), (1001004012, "主表生成代码失败，原因：它没有子表"))
        sub = dict(nopk["table"], templateType=15, parentMenuId=2, masterTableId=types_id,
                   subJoinColumnId=nopk["columns"][1]["id"], subJoinMany="true")
        self.assertTrue(ok(self.send("PUT", "/admin-api/infra/codegen/update", {"table": sub, "columns": nopk["columns"]})))
        paths = [f["filePath"] for f in ok(self.get(f"/admin-api/infra/codegen/preview?tableId={types_id}"))]
        self.assertIn("yudao-ui-admin-vue3/src/views/probe/types/components/NopkForm.vue", paths)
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
        self.assertEqual(ok(self.get("/admin-api/infra/codegen/table/page?tableName=probe_"))["total"], 0)
        self.assertEqual(run_sql("SELECT COUNT(*) FROM infra_codegen_column WHERE table_id IN "
                                 f"({types_id},{nopk_id},{multipk_id}) AND deleted = 0"), [["0"]])


if __name__ == "__main__":
    unittest.main()
