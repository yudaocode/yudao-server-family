"""Infra 代码生成的 HTTP E2E：/admin-api/infra/codegen/*（表结构读取、导入、修改、同步、删除、预览与下载）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：CodegenController（权限 infra:codegen:query/create/
update/delete）、CodegenServiceImpl（导入整体事务与校验顺序、update 的 NOT_NULL 策略、同步的 0/1 起始排序使已有字段
全部重建、批量删除不校验存在）、DatabaseTableServiceImpl（排除工作流、定时任务、Oracle 系统表与带 `$` 的表，按表名
排序，名称与注释区分大小写过滤）、CodegenBuilder（默认值）。在本轮专用库建探测表，字段推导对照
fixtures/codegen_mysql_meta.json（MyBatis Plus Generator 3.5.18.1 + Connector/J + CodegenBuilder 读取同一批 MySQL 8.4
表的 Java 实测结果，与 Go、Rust 侧共用同一份数据）。run.sh --db postgresql 时改建 PostgreSQL 探测表（含枚举、域、数组、
已删除的列、分区表、物化视图），对照 fixtures/codegen_postgres_meta.json（同版本 Generator + pgjdbc 42.7.14 读取同一批
PostgreSQL 17 表的 Java 实测结果，取自 e2e/go/fixtures 的同名文件）。预览与下载的后端文件为 NestJS TypeScript。
"""

import io
import datetime
import json
import os
import unittest
import urllib.parse
import zipfile

from e2e_support import create_tenant, is_postgres, request, root_admin, run_sql
from test_auth_login import UNAUTHORIZED, bearer
from test_system_admin import FORBIDDEN, api, error, granted_user, invalid, login_token, ok, root_token, tag

SYSTEM_ERROR = error(500, "系统异常")
NOT_IMPLEMENTED = error(501, "功能未实现/未开启")
TABLE_NOT_EXISTS = error(1_001_004_004, "表定义不存在")

PROBE_DDL = [
    """CREATE TABLE probe_types (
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
      c_varchar varchar(255) NOT NULL DEFAULT '' COMMENT '名字 \\"双引号\\" ''单引号''',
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
    ) COMMENT = '类型探测表'""",
    "CREATE TABLE probe_nopk (name varchar(20) NOT NULL COMMENT '名称', sort int NULL COMMENT '排序') "
    "COMMENT = '无主键\\r\\n两行'",
    "CREATE TABLE probe_nocomment (id bigint NOT NULL PRIMARY KEY COMMENT '编号')",
    "CREATE TABLE probe_blank (id bigint NOT NULL PRIMARY KEY COMMENT '  ') COMMENT = '  '",
    "CREATE TABLE probe_colnull (id bigint NOT NULL PRIMARY KEY COMMENT '编号', x int NULL) COMMENT = '字段缺注释'",
    "CREATE TABLE probe_multipk (a int NOT NULL COMMENT 'A', b int NOT NULL COMMENT 'B', PRIMARY KEY (a, b)) "
    "COMMENT = '联合主键'",
    "CREATE TABLE Probe_Upper (Id bigint NOT NULL PRIMARY KEY COMMENT '编号') COMMENT = '大写表名'",
    # 列表时按名排除的表
    "CREATE TABLE act_node_e2e_cg (id int PRIMARY KEY COMMENT 'x') COMMENT = '工作流'",
    "CREATE TABLE QRTZ_NODE_E2E_CG (id int PRIMARY KEY COMMENT 'x') COMMENT = '定时'",
    "CREATE TABLE hs_node_e2e_cg (id int PRIMARY KEY COMMENT 'x') COMMENT = 'hs'",
    "CREATE TABLE `node_e2e_cg$x` (id int PRIMARY KEY COMMENT 'x') COMMENT = 'dollar'",
    "CREATE VIEW probe_view AS SELECT id FROM probe_types",
]

# 表、字段与 Rust 侧 PROBE_DDL_POSTGRES 一致（字段推导对照同一份 Java 结果）；名称改成 Node 专用前缀
PROBE_DDL_POSTGRES = [
    "CREATE TYPE node_e2e_cg_mood AS ENUM ('a', 'b')",
    "CREATE DOMAIN node_e2e_cg_domain AS varchar(16) NOT NULL",
    """CREATE TABLE probe_types (
      id bigint NOT NULL,
      c_int int NOT NULL,
      c_smallint smallint NULL,
      c_dropped int NULL,
      c_bool bool NULL,
      c_bit1 bit(1) NOT NULL DEFAULT B'0',
      c_bit8 bit(8) NULL,
      c_varbit varbit(8) NULL,
      c_dec102 numeric(10,2) NULL,
      c_dec100 numeric(10,0) NULL,
      c_dec50 numeric(5,0) NULL,
      c_dec40 numeric(4,0) NULL,
      c_dec190 numeric(19,0) NULL,
      c_numeric numeric NULL,
      c_real real NULL,
      c_double double precision NULL,
      c_money money NULL,
      c_char char(10) NULL,
      c_varchar varchar(255) NOT NULL DEFAULT '',
      c_text text NULL,
      c_json json NULL,
      c_jsonb jsonb NULL,
      c_uuid uuid NULL,
      c_xml xml NULL,
      c_inet inet NULL,
      c_date date NULL,
      c_timestamp timestamp NOT NULL,
      c_timestamp3 timestamp(3) NULL,
      c_timestamptz timestamptz NULL,
      c_time time NULL,
      c_timetz timetz NULL,
      c_bytea bytea NULL,
      c_int_array int[] NULL,
      c_enum node_e2e_cg_mood NULL,
      c_domain node_e2e_cg_domain,
      c_oid oid NULL,
      c_name name NULL,
      "USER_ID" bigint NULL,
      "userName" varchar(30) NULL,
      avatar_url varchar(255) NULL,
      cancel_reason varchar(255) NULL,
      memo varchar(255) NULL,
      creator varchar(64) NULL DEFAULT '',
      create_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
      updater varchar(64) NULL DEFAULT '',
      update_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
      deleted int2 NOT NULL DEFAULT 0,
      tenant_id int8 NOT NULL DEFAULT 0,
      PRIMARY KEY (id)
    )""",
    "ALTER TABLE probe_types DROP COLUMN c_dropped",
    "COMMENT ON TABLE probe_types IS '类型探测表'",
    *(f"COMMENT ON COLUMN probe_types.{column} IS '{comment}'" for column, comment in (
        ("id", "编号"), ("c_int", "整数"), ("c_smallint", "小整数"), ("c_bool", "布尔"), ("c_bit1", "是否"),
        ("c_bit8", "位串"), ("c_varbit", "变长位串"), ("c_dec102", "金额 price"), ("c_dec100", "十位"),
        ("c_dec50", "五位"), ("c_dec40", "四位"), ("c_dec190", "十九位"), ("c_numeric", "数值"), ("c_real", "单精度"),
        ("c_double", "双精度"), ("c_money", "货币"), ("c_char", "定长"), ("c_varchar", "名字 \"双引号\" ''单引号''"),
        ("c_text", "内容 content"), ("c_json", "JSON"), ("c_jsonb", "JSONB"), ("c_uuid", "UUID"), ("c_xml", "XML"),
        ("c_inet", "地址"), ("c_date", "日期"), ("c_timestamp", "创建时间"), ("c_timestamp3", "毫秒时间"),
        ("c_timestamptz", "时区时间"), ("c_time", "时刻"), ("c_timetz", "时区时刻"), ("c_bytea", "二进制"),
        ("c_int_array", "数组"), ("c_enum", "枚举 type"), ("c_domain", "域"), ("c_oid", "对象编号"), ("c_name", "名称"),
        ('"USER_ID"', "用户编号"), ('"userName"', "用户名"), ("avatar_url", "头像地址"), ("cancel_reason", "原因"),
        ("memo", "备注 memo"), ("creator", "创建者"), ("create_time", "创建时间"), ("updater", "更新者"),
        ("update_time", "更新时间"), ("deleted", "是否删除"), ("tenant_id", "租户编号"))),
    "CREATE TABLE probe_nopk (name varchar(20) NOT NULL, sort int NULL)",
    "COMMENT ON TABLE probe_nopk IS E'无主键\\r\\n两行'",
    "COMMENT ON COLUMN probe_nopk.name IS '名称'",
    "COMMENT ON COLUMN probe_nopk.sort IS '排序'",
    "CREATE TABLE probe_nocomment (id bigint NOT NULL PRIMARY KEY)",
    "COMMENT ON COLUMN probe_nocomment.id IS '编号'",
    "CREATE TABLE probe_blank (id bigint NOT NULL PRIMARY KEY)",
    "COMMENT ON TABLE probe_blank IS '  '",
    "COMMENT ON COLUMN probe_blank.id IS '  '",
    "CREATE TABLE probe_colnull (id bigint NOT NULL PRIMARY KEY, x int NULL)",
    "COMMENT ON TABLE probe_colnull IS '字段缺注释'",
    "COMMENT ON COLUMN probe_colnull.id IS '编号'",
    "CREATE TABLE probe_multipk (a int NOT NULL, b int NOT NULL, PRIMARY KEY (b, a))",
    "COMMENT ON TABLE probe_multipk IS '联合主键'",
    "COMMENT ON COLUMN probe_multipk.a IS 'A'",
    "COMMENT ON COLUMN probe_multipk.b IS 'B'",
    'CREATE TABLE "Probe_Upper" ("Id" bigint NOT NULL PRIMARY KEY)',
    """COMMENT ON TABLE "Probe_Upper" IS '大写表名'""",
    """COMMENT ON COLUMN "Probe_Upper"."Id" IS '编号'""",
    # 分区表与分区都列出
    "CREATE TABLE probe_part (id bigint NOT NULL, d date NOT NULL) PARTITION BY RANGE (d)",
    "COMMENT ON TABLE probe_part IS '分区表'",
    "CREATE TABLE probe_part_2026 PARTITION OF probe_part FOR VALUES FROM ('2026-01-01') TO ('2027-01-01')",
    # 列表时按名排除的表；视图、物化视图不列出
    "CREATE TABLE act_node_e2e_cg (id int PRIMARY KEY)",
    'CREATE TABLE "QRTZ_NODE_E2E_CG" (id int PRIMARY KEY)',
    "CREATE TABLE hs_node_e2e_cg (id int PRIMARY KEY)",
    'CREATE TABLE "node_e2e_cg$x" (id int PRIMARY KEY)',
    "CREATE VIEW probe_view AS SELECT id FROM probe_types",
    "CREATE MATERIALIZED VIEW probe_mview AS SELECT id FROM probe_types",
]

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures",
                       "codegen_postgres_meta.json" if is_postgres() else "codegen_mysql_meta.json")
COLUMN_KEYS = ["columnName", "dataType", "columnComment", "nullable", "primaryKey", "ordinalPosition", "javaType",
               "javaField", "createOperation", "updateOperation", "listOperation", "listOperationCondition",
               "listOperationResult", "htmlType"]
TABLE_KEYS = ["id", "scene", "tableName", "tableComment", "remark", "moduleName", "businessName", "className",
              "classComment", "author", "templateType", "frontType", "parentMenuId", "masterTableId", "subJoinColumnId",
              "subJoinMany", "treeParentColumnId", "treeNameColumnId", "dataSourceConfigId", "createTime", "updateTime"]
COLUMN_RESP_KEYS = ["id", "tableId", "columnName", "dataType", "columnComment", "nullable", "primaryKey",
                    "ordinalPosition", "javaType", "javaField", "dictType", "example", "createOperation",
                    "updateOperation", "listOperation", "listOperationCondition", "listOperationResult", "htmlType",
                    "createTime"]

_PROBES = False


def setup_probes():
    """本轮库建一次探测表（各用例共用，导入后的修改都在本轮新建的表上做）。"""
    global _PROBES
    if not _PROBES:
        if is_postgres():
            run_sql(";\n".join(PROBE_DDL_POSTGRES) + ";", rewrite=False)
        else:
            run_sql(";\n".join(PROBE_DDL) + ";")
        _PROBES = True


def fixture():
    with open(FIXTURE, encoding="utf-8") as handle:
        return {item["name"]: item for item in json.load(handle)}


def create_list(names, data_source_config_id=0):
    return api("POST", "/infra/codegen/create-list", body={"dataSourceConfigId": data_source_config_id,
                                                            "tableNames": names})


def detail(table_id):
    body = api("GET", "/infra/codegen/detail", query={"tableId": table_id})
    assert body["code"] == 0, body
    return body["data"]


def table_list():
    body = api("GET", "/infra/codegen/table/list", query={"dataSourceConfigId": 0})
    assert body["code"] == 0, body
    return body["data"]


def new_table(comment="新表"):
    """建一张本用例专用的表（名字带随机后缀），返回表名。"""
    name = "probe_e2e_" + tag()
    if is_postgres():
        run_sql(f"CREATE TABLE {name} (id bigint NOT NULL PRIMARY KEY, user_name varchar(30) NOT NULL, "
                f"status smallint NULL); COMMENT ON TABLE {name} IS '{comment}'; "
                f"COMMENT ON COLUMN {name}.id IS '编号'; COMMENT ON COLUMN {name}.user_name IS '名字'; "
                f"COMMENT ON COLUMN {name}.status IS '状态';", rewrite=False)
        return name
    run_sql(f"CREATE TABLE {name} (id bigint NOT NULL AUTO_INCREMENT PRIMARY KEY COMMENT '编号', "
            f"user_name varchar(30) NOT NULL COMMENT '名字', status tinyint NULL COMMENT '状态') COMMENT = '{comment}';")
    return name


def add_column(name, column, definition, comment=None):
    """给表加一列（comment 为 None 时不写注释）。"""
    if is_postgres():
        sql = f"ALTER TABLE {name} ADD COLUMN {column} {definition};"
        if comment is not None:
            sql += f" COMMENT ON COLUMN {name}.{column} IS '{comment}';"
        run_sql(sql, rewrite=False)
        return
    run_sql(f"ALTER TABLE {name} ADD COLUMN {column} {definition}" +
            ("" if comment is None else f" COMMENT '{comment}'") + ";")


def import_one(name):
    body = create_list([name])
    assert body["code"] == 0, body
    return body["data"][0]


def update_body(data, **table_changes):
    """detail 的结果改成 update 的请求体：前端原样回传 table 与 columns（含多余的只读字段）。"""
    table = dict(data["table"])
    table.setdefault("parentMenuId", 1)
    if table["parentMenuId"] is None:
        table["parentMenuId"] = 1
    table.update(table_changes)
    return {"table": table, "columns": [dict(column) for column in data["columns"]]}


class CodegenTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        setup_probes()

    def test_db_table_list(self):
        body = api("GET", "/infra/codegen/db/table/list", query={"dataSourceConfigId": 0, "name": "robe_"})
        self.assertEqual(body["code"], 0, body)
        names = [item["name"] for item in body["data"]]
        expected = ["Probe_Upper", "probe_blank", "probe_colnull", "probe_multipk", "probe_nocomment", "probe_nopk",
                    "probe_types"]
        if is_postgres():
            # 分区表（relkind p）与分区都列出
            expected = expected[:6] + ["probe_part", "probe_part_2026"] + expected[6:]
        self.assertEqual([name for name in names if not name.startswith("probe_e2e_")], expected)
        self.assertEqual(names, sorted(names))  # String#compareTo：大写在前
        by_name = {item["name"]: item for item in body["data"]}
        self.assertEqual(list(by_name["probe_types"]), ["name", "comment"])
        self.assertEqual(by_name["probe_nopk"]["comment"], "无主键\t两行")
        self.assertEqual(by_name["probe_blank"]["comment"], "")
        self.assertEqual(by_name["probe_nocomment"]["comment"], "")
        # 名称与注释的过滤区分大小写；不带过滤时排除工作流、定时任务、Oracle 系统表、带 $ 的表与视图
        filtered = api("GET", "/infra/codegen/db/table/list", query={"dataSourceConfigId": 0, "name": "PROBE"})
        self.assertEqual(filtered, ok([]))
        commented = api("GET", "/infra/codegen/db/table/list",
                        query={"dataSourceConfigId": 0, "name": "", "comment": "两行"})
        self.assertEqual(commented, ok([{"name": "probe_nopk", "comment": "无主键\t两行"}]))
        everything = [item["name"] for item in api("GET", "/infra/codegen/db/table/list",
                                                  query={"dataSourceConfigId": 0})["data"]]
        for excluded in ("act_node_e2e_cg", "QRTZ_NODE_E2E_CG", "hs_node_e2e_cg", "node_e2e_cg$x", "probe_view", "probe_mview"):
            self.assertNotIn(excluded, everything)
        self.assertIn("system_users", everything)
        self.assertIn("infra_codegen_table", everything)
        # 数据源不存在、缺参
        self.assertEqual(api("GET", "/infra/codegen/db/table/list", query={"dataSourceConfigId": 987654321}),
                         SYSTEM_ERROR)
        self.assertEqual(api("GET", "/infra/codegen/db/table/list"), error(400, "请求参数缺失:dataSourceConfigId"))

    def test_import_matches_java(self):
        expected = fixture()
        names = ["probe_types", "probe_nopk", "probe_multipk", "Probe_Upper"]
        body = create_list(names)
        self.assertEqual(body["code"], 0, body)
        ids = body["data"]
        self.assertEqual(len(ids), 4)
        self.assertEqual(ids, sorted(ids))
        nickname = root_admin()["username"]
        for name, table_id in zip(names, ids):
            data = detail(table_id)
            table, columns = data["table"], data["columns"]
            self.assertEqual(list(table), TABLE_KEYS)
            want = expected[name]
            for key, value in want["table"].items():
                self.assertEqual(table[key], value, f"{name}.{key}")
            self.assertEqual((table["id"], table["scene"], table["frontType"], table["author"],
                              table["dataSourceConfigId"], table["remark"], table["parentMenuId"],
                              table["subJoinMany"]), (table_id, 1, 20, nickname, 0, None, None, None))
            self.assertEqual(len(columns), len(want["columns"]), name)
            for index, (got, column) in enumerate(zip(columns, want["columns"])):
                self.assertEqual(list(got), COLUMN_RESP_KEYS)
                wanted = {key: column[key] for key in COLUMN_KEYS}
                if name == "probe_nopk" and index == 0:
                    wanted["primaryKey"] = True  # 没有主键时导入把第一列设为主键（其它默认值仍按非主键）
                self.assertEqual({key: got[key] for key in COLUMN_KEYS}, wanted, f"{name}.{column['columnName']}")
                self.assertEqual(got["example"] is not None, column["exampleSet"], f"{name}.{column['columnName']}")
                self.assertEqual((got["tableId"], got["dictType"]), (table_id, ""))
        # 已导入的表从数据库表列表中移除
        listed = [item["name"] for item in api("GET", "/infra/codegen/db/table/list",
                                               query={"dataSourceConfigId": 0, "name": "probe"})["data"]]
        for name in names:
            self.assertNotIn(name, listed)
        # 再次导入：表定义已经存在
        self.assertEqual(create_list(["probe_types"]), error(1_001_004_002, "表定义已经存在"))
        # 表名按 Java 的「忽略大小写相等或正则全匹配」取第一张
        self.assertEqual(create_list(["PROBE_TYPES"]), error(1_001_004_002, "表定义已经存在"))

    def test_import_errors(self):
        self.assertEqual(create_list(["probe_nocomment"]), error(1_001_004_008, "数据库的表注释未填写"))
        self.assertEqual(create_list(["probe_blank"]), error(1_001_004_008, "数据库的表注释未填写"))
        self.assertEqual(create_list(["probe_colnull"]), error(1_001_004_009, "数据库的表字段(x)注释未填写"))
        self.assertEqual(create_list(["no_such_table_" + tag()]), error(1_001_004_001, "导入的表不存在"))
        self.assertEqual(create_list([]), ok([]))
        self.assertEqual(create_list(["probe_types"], data_source_config_id=987654321), SYSTEM_ERROR)
        # 一个事务：后一张失败时前一张也不留
        fresh = new_table()
        self.assertEqual(create_list([fresh, "probe_nocomment"]), error(1_001_004_008, "数据库的表注释未填写"))
        self.assertNotIn(fresh, [item["tableName"] for item in table_list()])
        # 同一请求里重复的表名：第二次已存在，整体回滚
        self.assertEqual(create_list([fresh, fresh]), error(1_001_004_002, "表定义已经存在"))
        self.assertNotIn(fresh, [item["tableName"] for item in table_list()])
        # 校验
        self.assertEqual(api("POST", "/infra/codegen/create-list", body={"tableNames": []}),
                         invalid("数据源配置的编号不能为空"))
        self.assertEqual(api("POST", "/infra/codegen/create-list", body={"dataSourceConfigId": 0}),
                         invalid("表名数组不能为空"))

    def test_update(self):
        table_id = import_one(new_table("更新表"))
        data = detail(table_id)
        body = update_body(data, remark="备注一", className="Renamed", parentMenuId=2, treeNameColumnId=5)
        columns = body["columns"]
        # 前端 checkbox 提交字符串 "true"/"false"
        columns[1].update(dictType="system_user_sex", htmlType="select", listOperation="false", nullable="true",
                          example=None, extraField="忽略")
        body["table"]["isParentMenuIdValid"] = True
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        updated = detail(table_id)
        self.assertEqual((updated["table"]["remark"], updated["table"]["className"], updated["table"]["parentMenuId"],
                          updated["table"]["treeNameColumnId"]), ("备注一", "Renamed", 2, 5))
        column = updated["columns"][1]
        self.assertEqual((column["dictType"], column["htmlType"], column["listOperation"], column["nullable"]),
                         ("system_user_sex", "select", False, True))
        self.assertEqual(column["example"], data["columns"][1]["example"])  # null 不更新
        # NOT_NULL：remark、parentMenuId 为 null 时保持原值（scene=2 时上级菜单可以为空）
        body = update_body(updated, remark=None, parentMenuId=None, scene=2)
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        again = detail(table_id)["table"]
        self.assertEqual((again["remark"], again["parentMenuId"], again["scene"]), ("备注一", 2, 2))

        # 校验：上级菜单、模块名与类名的格式、嵌套字段的 NotNull
        body = update_body(updated, parentMenuId=None)
        body["table"]["parentMenuId"] = None
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body),
                         invalid("上级菜单不能为空，请前往 [修改生成配置 -> 生成信息] 界面，设置“上级菜单”字段"))
        self.assertEqual(api("PUT", "/infra/codegen/update", body=update_body(updated, moduleName="Bad")),
                         invalid("模块名只能由小写字母和数字组成，且不能以数字开头"))
        self.assertEqual(api("PUT", "/infra/codegen/update", body=update_body(updated, className="bad")),
                         invalid("类名称必须以大写字母开头，且只能由字母和数字组成"))
        body = update_body(updated)
        body["columns"][0]["htmlType"] = None
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), invalid("显示类型不能为空"))
        self.assertEqual(api("PUT", "/infra/codegen/update", body={"columns": []}), invalid("表定义不能为空"))
        self.assertEqual(api("PUT", "/infra/codegen/update", body={"table": update_body(updated)["table"]}),
                         invalid("字段定义不能为空"))
        # 类型错误：值无法转换时带原值，结构不匹配时带完整路径
        body = update_body(updated)
        body["columns"][0]["nullable"] = "abc"
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), error(400, "请求参数类型错误:abc"))
        body = update_body(updated)
        body["columns"][1]["ordinalPosition"] = {"x": 1}
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body),
                         error(400, "请求参数类型错误:columns[1].ordinalPosition"))
        body = update_body(updated)
        body["table"] = "abc"
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), error(400, "请求参数类型错误:table"))

        # 表不存在；子表模板校验主表与关联字段
        self.assertEqual(api("PUT", "/infra/codegen/update", body=update_body(updated, id=987654321)), TABLE_NOT_EXISTS)
        self.assertEqual(api("PUT", "/infra/codegen/update",
                             body=update_body(updated, templateType=15, masterTableId=987654321)),
                         error(1_001_004_010, "主表(id=987654321)定义不存在，请检查"))
        self.assertEqual(api("PUT", "/infra/codegen/update", body=update_body(updated, templateType=15)),
                         error(1_001_004_010, "主表(id=null)定义不存在，请检查"))
        self.assertEqual(api("PUT", "/infra/codegen/update",
                             body=update_body(updated, templateType=15, masterTableId=table_id, subJoinColumnId=1)),
                         error(1_001_004_011, "子表的字段(id=1)不存在，请检查"))
        join_id = updated["columns"][0]["id"]
        self.assertEqual(api("PUT", "/infra/codegen/update",
                             body=update_body(updated, templateType=15, masterTableId=table_id,
                                              subJoinColumnId=join_id, subJoinMany="true")), ok(True))
        self.assertEqual((detail(table_id)["table"]["templateType"], detail(table_id)["table"]["subJoinMany"]),
                         (15, True))

    def test_page_and_list(self):
        name = new_table("分页表")
        table_id = import_one(name)
        page = api("GET", "/infra/codegen/table/page", query={"pageNo": 1, "pageSize": 5, "tableName": name})
        self.assertEqual(page["code"], 0, page)
        self.assertEqual((page["data"]["total"], [item["id"] for item in page["data"]["list"]]), (1, [table_id]))
        self.assertEqual(list(page["data"]["list"][0]), TABLE_KEYS)
        created = run_sql(f"SELECT DATE_FORMAT(create_time, '%Y-%m-%d %H:%i:%s') FROM infra_codegen_table "
                          f"WHERE id = {table_id};")[0][0]
        # MySQL datetime 只到秒；PostgreSQL timestamp 存到微秒（Java 同样写入带小数的当前时间），上界放宽一秒
        upper = created
        if is_postgres():
            upper = (datetime.datetime.strptime(created, "%Y-%m-%d %H:%M:%S") +
                     datetime.timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")
        ranged = api("GET", "/infra/codegen/table/page",
                     query={"tableName": name, "createTime[0]": created, "createTime[1]": upper})
        self.assertEqual(ranged["data"]["total"], 1, ranged)
        ranged = api("GET", "/infra/codegen/table/page",
                     query={"tableName": name, "createTime[0]": "2000-01-01 00:00:00",
                            "createTime[1]": "2000-01-02 00:00:00"})
        self.assertEqual(ranged["data"]["total"], 0, ranged)
        commented = api("GET", "/infra/codegen/table/page", query={"tableComment": "分页", "className": "E2e"})
        self.assertIn(table_id, [item["id"] for item in commented["data"]["list"]])
        # 按 update_time 倒序：刚修改的在最前
        run_sql(f"UPDATE infra_codegen_table SET update_time = '2099-01-01 00:00:00' WHERE id = {table_id};")
        first = api("GET", "/infra/codegen/table/page", query={"pageNo": 1, "pageSize": 1})["data"]["list"][0]
        self.assertEqual(first["id"], table_id)
        run_sql(f"UPDATE infra_codegen_table SET update_time = NOW() WHERE id = {table_id};")
        self.assertIn(table_id, [item["id"] for item in table_list()])
        self.assertEqual(api("GET", "/infra/codegen/table/page", query={"pageSize": 201}),
                         invalid("每页条数最大值为 200"))
        self.assertEqual(api("GET", "/infra/codegen/detail", query={"tableId": 987654321}),
                         ok({"table": None, "columns": []}))

    def test_sync(self):
        name = new_table("同步表")
        table_id = import_one(name)
        before = detail(table_id)["columns"]
        body = update_body(detail(table_id))
        body["columns"][1]["dictType"] = "system_user_sex"
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        # 已有字段排序从 1 起、库字段从 0 起比较，每次同步都重建全部字段（用户改过的配置丢失）
        self.assertEqual(api("PUT", "/infra/codegen/sync-from-db", query={"tableId": table_id}), ok(True))
        after = detail(table_id)["columns"]
        self.assertEqual([c["columnName"] for c in after], [c["columnName"] for c in before])
        self.assertEqual([c["ordinalPosition"] for c in after], [1, 2, 3])
        self.assertTrue(set(c["id"] for c in after).isdisjoint(c["id"] for c in before))
        self.assertEqual(after[1]["dictType"], "")
        deleted = run_sql(f"SELECT deleted + 0, updater FROM infra_codegen_column WHERE id = {before[1]['id']};")[0]
        self.assertEqual(deleted, ["1", str(root_admin()["user_id"])])
        # 新增字段
        add_column(name, "remark", "varchar(50) NULL", "备注")
        self.assertEqual(api("PUT", "/infra/codegen/sync-from-db", query={"tableId": table_id}), ok(True))
        self.assertEqual([c["columnName"] for c in detail(table_id)["columns"]], ["id", "user_name", "status", "remark"])
        # 新字段缺注释、表被删除
        add_column(name, "x", "int NULL")
        self.assertEqual(api("PUT", "/infra/codegen/sync-from-db", query={"tableId": table_id}),
                         error(1_001_004_009, "数据库的表字段(x)注释未填写"))
        run_sql(f"DROP TABLE {name};")
        self.assertEqual(api("PUT", "/infra/codegen/sync-from-db", query={"tableId": table_id}),
                         error(1_001_004_001, "导入的表不存在"))
        self.assertEqual(api("PUT", "/infra/codegen/sync-from-db", query={"tableId": 987654321}), TABLE_NOT_EXISTS)

    def test_delete(self):
        first, second, third = import_one(new_table()), import_one(new_table()), import_one(new_table())
        column_id = detail(first)["columns"][0]["id"]
        self.assertEqual(api("DELETE", "/infra/codegen/delete", query={"tableId": first}), ok(True))
        self.assertEqual(api("DELETE", "/infra/codegen/delete", query={"tableId": first}), TABLE_NOT_EXISTS)
        user_id = str(root_admin()["user_id"])
        self.assertEqual(run_sql(f"SELECT deleted + 0, updater FROM infra_codegen_table WHERE id = {first};")[0],
                         ["1", user_id])
        # 字段按 table_id 条件删除：只改 deleted（updater 仍是创建时的值）
        self.assertEqual(run_sql(f"SELECT deleted + 0 FROM infra_codegen_column WHERE id = {column_id};")[0], ["1"])
        self.assertEqual(detail(first), {"table": None, "columns": []})
        # 批量删除不校验存在；null 成员匹配不到行；空集合在删字段时生成 IN () 为系统异常
        self.assertEqual(api("DELETE", "/infra/codegen/delete-list",
                             query={"tableIds": f"{second},,987654321"}), ok(True))
        self.assertIsNone(detail(second)["table"])
        self.assertEqual(api("DELETE", "/infra/codegen/delete-list", query={"tableIds": ","}), ok(True))
        self.assertEqual(api("DELETE", "/infra/codegen/delete-list", query={"tableIds": ""}), SYSTEM_ERROR)
        self.assertIsNotNone(detail(third)["table"])
        self.assertEqual(api("DELETE", "/infra/codegen/delete-list", query=[("tableIds", third)]), ok(True))
        self.assertIsNone(detail(third)["table"])

    def test_permission(self):
        tenant = create_tenant("e2e-cg-" + tag())
        _, _, username, password = granted_user(tenant, ["infra:codegen:query"])
        token = login_token(tenant, username, password)
        self.assertEqual(api("GET", "/infra/codegen/table/list", query={"dataSourceConfigId": 0}, token=token,
                             tenant_id=tenant)["code"], 0)
        for method, path, query in (("POST", "/infra/codegen/create-list", None),
                                    ("PUT", "/infra/codegen/sync-from-db", {"tableId": 1}),
                                    ("DELETE", "/infra/codegen/delete", {"tableId": 1})):
            body = {"dataSourceConfigId": 0, "tableNames": []} if method == "POST" else None
            self.assertEqual(api(method, path, body=body, query=query, token=token, tenant_id=tenant), FORBIDDEN, path)
        self.assertEqual(request("GET", "/admin-api/infra/codegen/table/list?dataSourceConfigId=0"), UNAUTHORIZED)


    def test_preview_and_download(self):
        name = new_table("预览" + tag() + "表")
        table_id = import_one(name)
        data = detail(table_id)
        body = update_body(data, parentMenuId=1)
        body["columns"][2].update(dictType="common_status", htmlType="radio", listOperation=True)
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        table = detail(table_id)["table"]
        module, business, class_name = table["moduleName"], table["businessName"], table["className"]
        comment = table["classComment"]
        self.assertFalse(comment.endswith("表"))
        preview = api("GET", "/infra/codegen/preview", query={"tableId": table_id})
        self.assertEqual(preview["code"], 0, preview)
        files = preview["data"]
        self.assertEqual([list(item) for item in files], [["filePath", "code"]] * len(files))
        upper_module = module[:1].upper() + module[1:]
        simple = class_name
        if class_name.lower() != module and class_name.startswith(upper_module):
            simple = class_name[len(upper_module):]
        node = f"nodejs/src/{module}/{business}/{business}."
        self.assertEqual([item["filePath"] for item in files], [
            node + "repository.ts", node + "service.ts", node + "dto.ts", node + "controller.ts", node + "module.ts",
            node + "error-code.ts", "sql/sql.sql",
            f"yudao-ui-admin-vue3/src/views/{module}/{business}/index.vue",
            f"yudao-ui-admin-vue3/src/views/{module}/{business}/{simple}Form.vue",
            f"yudao-ui-admin-vue3/src/api/{module}/{business}/index.ts"])
        codes = {item["filePath"]: item["code"] for item in files}
        self.assertIn(f"_TABLE = '{name}';", codes[node + "repository.ts"])
        self.assertIn(f"export class {simple}Controller", codes[node + "controller.ts"])
        self.assertIn(f"@Module({{", codes[node + "module.ts"])
        self.assertIn("v-for=\"dict in getIntDictOptions(DICT_TYPE.COMMON_STATUS)\"",
                      codes[f"yudao-ui-admin-vue3/src/views/{module}/{business}/index.vue"])
        # 生成的菜单 SQL 能执行：一个菜单与五个按钮挂在上级菜单 1 下
        sql = codes["sql/sql.sql"]
        self.assertTrue(sql.startswith("-- 菜单 SQL\nINSERT INTO system_menu("), sql)
        if is_postgres():
            # PostgreSQL 分支按 lastval() 取菜单编号，要求 system_menu.id 默认取 system_menu_seq；根 SQL 的表没有默认值，
            # 在同一事务里临时加上默认值执行、再去掉（同 e2e/go）
            self.assertIn("v_parent_id := lastval();", sql)
            run_sql("BEGIN; ALTER TABLE system_menu ALTER COLUMN id SET DEFAULT nextval('system_menu_seq');\n" + sql +
                    "\nALTER TABLE system_menu ALTER COLUMN id DROP DEFAULT; COMMIT;", rewrite=False)
        else:
            run_sql(sql)
        menu = run_sql(f"SELECT id, parent_id, component, component_name FROM system_menu "
                       f"WHERE name = '{comment}管理' AND deleted = 0;")
        self.assertEqual(len(menu), 1, menu)
        self.assertEqual(menu[0][1:], ["1", f"{module}/{business}/index", class_name])
        buttons = run_sql(f"SELECT name, permission, sort FROM system_menu WHERE parent_id = {menu[0][0]} ORDER BY sort;")
        permission = buttons[0][1].rsplit(":", 1)[0]
        self.assertTrue(permission.startswith(module + ":"), permission)
        self.assertEqual(buttons, [[f"{comment}{label}", f"{permission}:{op}", str(index + 1)] for index, (label, op) in
                                   enumerate([("查询", "query"), ("创建", "create"), ("更新", "update"), ("删除", "delete"),
                                              ("导出", "export")])])
        run_sql(f"DELETE FROM system_menu WHERE id = {menu[0][0]} OR parent_id = {menu[0][0]};")
        # 下载：zip 里按预览的顺序与内容，DEFLATED，没有目录项
        query = urllib.parse.urlencode({"tableId": table_id})
        status, headers, payload = request("GET", "/admin-api/infra/codegen/download?" + query,
                                           headers=bearer(root_token(), None), raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/zip")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("Content-Disposition"),
                         "attachment;filename=\"codegen.zip\";filename*=UTF-8''codegen.zip")
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            entries = archive.infolist()
            self.assertEqual([entry.filename for entry in entries], [item["filePath"] for item in files])
            self.assertEqual({entry.compress_type for entry in entries}, {zipfile.ZIP_DEFLATED})
            for entry in entries:
                self.assertEqual(archive.read(entry).decode("utf-8"), codes[entry.filename])

        # 缺参、表不存在、字段不存在；数据源不存在为系统异常；首版之外的前端与模板类型为功能未实现
        self.assertEqual(api("GET", "/infra/codegen/preview"), error(400, "请求参数缺失:tableId"))
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": 987654321}), TABLE_NOT_EXISTS)
        self.assertEqual(api("GET", "/infra/codegen/download", query={"tableId": 987654321}), TABLE_NOT_EXISTS)
        run_sql(f"UPDATE infra_codegen_table SET data_source_config_id = 987654321 WHERE id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}), SYSTEM_ERROR)
        run_sql(f"UPDATE infra_codegen_table SET data_source_config_id = 0, front_type = 30 WHERE id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}), NOT_IMPLEMENTED)
        run_sql(f"UPDATE infra_codegen_table SET front_type = 20, template_type = 2 WHERE id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}), NOT_IMPLEMENTED)
        run_sql(f"UPDATE infra_codegen_table SET template_type = 10 WHERE id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}),
                         error(1_001_004_012, "主表生成代码失败，原因：它没有子表"))
        sub_id = import_one(new_table("子表"))
        run_sql(f"UPDATE infra_codegen_table SET template_type = 15, master_table_id = {table_id}, "
                f"sub_join_column_id = 1 WHERE id = {sub_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}),
                         error(1_001_004_011, f"子表的字段(id={sub_id})不存在，请检查"))
        join_id = detail(sub_id)["columns"][0]["id"]
        run_sql(f"UPDATE infra_codegen_table SET sub_join_column_id = {join_id} WHERE id = {sub_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}), NOT_IMPLEMENTED)
        # 子表单独生成按单表模板
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": sub_id})["code"], 0)
        run_sql(f"UPDATE infra_codegen_column SET deleted = 1 WHERE table_id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}),
                         error(1_001_004_005, "字段义不存在"))

    def test_preview_unrepresentable_fields(self):
        # Node 专属（nodejs/AGENTS.md 第 13 节「代码生成」）：两列配置成同一个属性名时 Java 照常预览（生成的 DO 重复声明、
        # 编译不过），NestJS 生成物一个 JSON 键带不了两个值，预览与下载返回 501 并写明冲突，不再略过第二列；只差大小写的
        # 属性照常分别生成
        name = new_table("别名" + tag() + "表")
        for column, comment in (("v_first", "甲价"), ("v_second", "乙价"), ("v_small", "小写"), ("v_cap", "大写")):
            add_column(name, column, "varchar(30) NULL", comment)
        table_id = import_one(name)
        body = update_body(detail(table_id))
        fields = {"v_first": "sharedPrice", "v_second": "sharedPrice", "v_small": "priceTag", "v_cap": "PriceTag"}
        for column in body["columns"]:
            if column["columnName"] in fields:
                column["javaField"] = fields[column["columnName"]]
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        conflict = error(501, "属性名(sharedPrice)重复（字段 v_first、v_second），NestJS 生成物无法分别读写，请调整字段的 Java 属性名")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}), conflict)
        self.assertEqual(api("GET", "/infra/codegen/download", query={"tableId": table_id}), conflict)
        for column in body["columns"]:
            if column["columnName"] == "v_second":
                column["javaField"] = "sharedPrice2"
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        preview = api("GET", "/infra/codegen/preview", query={"tableId": table_id})
        self.assertEqual(preview["code"], 0, preview)
        dto = next(item["code"] for item in preview["data"] if item["filePath"].endswith(".dto.ts"))
        for field in ("sharedPrice", "sharedPrice2", "priceTag", "PriceTag"):
            self.assertIn(f"  {field}!: string | null;", dto)

    def test_preview_permission(self):
        tenant = create_tenant("e2e-cgp-" + tag())
        _, _, username, password = granted_user(tenant, ["infra:codegen:query"])
        token = login_token(tenant, username, password)
        for path in ("/infra/codegen/preview", "/infra/codegen/download"):
            self.assertEqual(api("GET", path, query={"tableId": 1}, token=token, tenant_id=tenant), FORBIDDEN, path)
            # 参数校验先于权限
            self.assertEqual(api("GET", path, token=token, tenant_id=tenant), error(400, "请求参数缺失:tableId"), path)
            self.assertEqual(request("GET", "/admin-api" + path + "?tableId=1"), UNAUTHORIZED, path)


if __name__ == "__main__":
    unittest.main()
