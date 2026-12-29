"""Infra 代码生成的 HTTP E2E：/admin-api/infra/codegen/*（表结构读取、导入、修改、同步、删除、预览与下载）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：CodegenController（权限 infra:codegen:query/create/
update/delete）、CodegenServiceImpl（导入整体事务与校验顺序、update 的 NOT_NULL 策略、同步的 0/1 起始排序使已有字段
全部重建、批量删除不校验存在）、DatabaseTableServiceImpl（排除工作流、定时任务、Oracle 系统表与带 `$` 的表，按表名
排序，名称与注释区分大小写过滤）、CodegenBuilder（默认值）。在本轮专用库建探测表，字段推导对照
e2e/support/fixtures/codegen_mysql_meta.json（MyBatis Plus Generator 3.5.18.1 + Connector/J + CodegenBuilder 读取同一批 MySQL 8.4
表的 Java 实测结果，与 Rust 侧共用同一份数据）。run.sh --db postgresql 时改建 PostgreSQL 探测表（含枚举、域、数组、
已删除的列、分区表、物化视图），对照 e2e/support/fixtures/codegen_postgres_meta.json（同版本 Generator + pgjdbc 42.7.14 读取同一批
PostgreSQL 17 表的 Java 实测结果，取自 Rust 侧 rust/server/tests/fixtures/ 的同名文件，去掉了 Rust 专用的分区表条目）。
"""

import datetime
import io
import unittest

from codegen_fixtures import PreviewAssertions
import urllib.parse
import zipfile

from codegen_fixtures import fixture, setup_probes, sqlserver_description
from e2e_support import create_tenant, env, is_postgres, is_sqlserver, request, root_admin, run_sql
from test_auth_login import UNAUTHORIZED, bearer
from test_system_admin import FORBIDDEN, api, error, granted_user, invalid, login_token, ok, root_token, tag

SYSTEM_ERROR = error(500, "系统异常")
TABLE_NOT_EXISTS = error(1_001_004_004, "表定义不存在")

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
    if is_sqlserver():
        ddl = [f"CREATE TABLE {name} (id bigint IDENTITY PRIMARY KEY, user_name nvarchar(30) NOT NULL, status tinyint NULL)",
               sqlserver_description(name, comment), sqlserver_description(name, "编号", "id"),
               sqlserver_description(name, "名字", "user_name"), sqlserver_description(name, "状态", "status")]
        run_sql(";\n".join(ddl), rewrite=False)
        return name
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
    if is_sqlserver():
        sql = f"ALTER TABLE {name} ADD {column} {definition};"
        if comment is not None:
            sql += sqlserver_description(name, comment, column)
        run_sql(sql, rewrite=False)
        return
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


__all__ = [
    "SYSTEM_ERROR", "TABLE_NOT_EXISTS", "api", "detail", "import_one", "new_table",
    "setup_probes", "update_body",
]


class CodegenTest(PreviewAssertions, unittest.TestCase):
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
        if env("E2E_DB_KIND") == "opengauss":
            # openGauss 的分区不是独立表。核实 2026 年分区的两个边界，列表只返回父表。
            partitions = run_sql(
                "SELECT p.relname, p.boundaries[1] FROM pg_partition p JOIN pg_class c ON c.oid = p.parentid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = current_schema() "
                "AND c.relname = 'probe_part' AND p.parttype = 'p' ORDER BY p.boundaries[1];", rewrite=False)
            self.assertEqual(partitions, [["probe_part_before", "2026-01-01"], ["probe_part_2026", "2027-01-01"]])
            expected.insert(6, "probe_part")
        elif is_postgres():
            # PostgreSQL 把分区表（relkind p）和分区都登记为可独立访问的表。
            expected = expected[:6] + ["probe_part", "probe_part_2026"] + expected[6:]
        self.assertEqual([name for name in names if not name.startswith("probe_e2e_")], expected)
        self.assertEqual(names, sorted(names))  # String#compareTo：大写在前
        by_name = {item["name"]: item for item in body["data"]}
        if is_postgres():
            self.assertEqual(by_name["probe_part"]["comment"], "分区表")
        self.assertCountEqual(list(by_name["probe_types"]), ["name", "comment"])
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
        for excluded in ("act_e2e_cg", "QRTZ_E2E_CG", "hs_e2e_cg", "e2e_cg$x", "probe_view", "probe_mview"):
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
            self.assertCountEqual(list(table), TABLE_KEYS)
            want = expected[name]
            for key, value in want["table"].items():
                self.assertEqual(table[key], value, f"{name}.{key}")
            self.assertEqual((table["id"], table["scene"], table["frontType"], table["author"],
                              table["dataSourceConfigId"], table["remark"], table["parentMenuId"],
                              table["subJoinMany"]), (table_id, 1, 20, nickname, 0, None, None, None))
            self.assertEqual(len(columns), len(want["columns"]), name)
            for index, (got, column) in enumerate(zip(columns, want["columns"])):
                self.assertCountEqual(list(got), COLUMN_RESP_KEYS)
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
        # columns 的 null 成员：@Valid 跳过，过了表存在性校验后在 service 里滤掉（成功）；表不存在时先报表不存在
        body = update_body(updated)
        body["columns"] = [None, *body["columns"], None]
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        body["table"]["id"] = 987654321
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), TABLE_NOT_EXISTS)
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
        self.assertCountEqual(list(page["data"]["list"][0]), TABLE_KEYS)
        created = run_sql(f"SELECT DATE_FORMAT(create_time, '%Y-%m-%d %H:%i:%s') FROM infra_codegen_table "
                          f"WHERE id = {table_id};")[0][0]
        # MySQL datetime 只到秒；PostgreSQL timestamp 存到微秒（Java 同样写入带小数的当前时间），上界放宽一秒
        upper = created
        if is_postgres() or is_sqlserver():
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
        codes = self.assert_preview_files(files, name, module, business, simple)
        self.assertIn("v-for=\"dict in getIntDictOptions(DICT_TYPE.COMMON_STATUS)\"",
                      codes[f"yudao-ui-admin-vue3/src/views/{module}/{business}/index.vue"])
        # 生成的菜单 SQL 能执行：一个菜单与五个按钮挂在上级菜单 1 下
        sql = codes["sql/sql.sql"]
        self.assertTrue(sql.startswith("-- 菜单 SQL\nINSERT INTO system_menu("), sql)
        self.run_menu_sql(sql)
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
        self.assertEqual(headers.get("Content-Type"), "application/zip;charset=UTF-8")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("Content-Disposition"),
                         "attachment;filename=\"codegen.zip\";filename*=UTF-8''codegen.zip")
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            self.assertIsNone(archive.testzip())
            entries = archive.infolist()
            self.assertEqual([entry.filename for entry in entries], [item["filePath"] for item in files])
            self.assertEqual({entry.compress_type for entry in entries}, {zipfile.ZIP_DEFLATED})
            for entry in entries:
                self.assertEqual(archive.read(entry).decode("utf-8"), codes[entry.filename])

        # 缺参、表不存在、字段不存在；数据源不存在为系统异常
        self.assertEqual(api("GET", "/infra/codegen/preview"), error(400, "请求参数缺失:tableId"))
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": 987654321}), TABLE_NOT_EXISTS)
        self.assertEqual(api("GET", "/infra/codegen/download", query={"tableId": 987654321}), TABLE_NOT_EXISTS)
        run_sql(f"UPDATE infra_codegen_table SET data_source_config_id = 987654321 WHERE id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}), SYSTEM_ERROR)

    def test_preview_vben2(self):
        table_id = import_one(new_table())
        run_sql(f"UPDATE infra_codegen_table SET front_type = 30 WHERE id = {table_id};")
        preview = api("GET", "/infra/codegen/preview", query={"tableId": table_id})
        self.assertEqual(preview["code"], 0, preview)
        paths = [f["filePath"] for f in preview["data"] if f["filePath"].startswith("yudao-ui-admin-vben/src/")]
        for suffix in (".data.ts", "/index.vue", "Modal.vue", "/index.ts"):
            self.assertTrue(any(path.endswith(suffix) for path in paths), paths)

    def test_preview_tree(self):
        name = new_table()
        add_column(name, "parent_id", "bigint", "父编号")
        table_id = import_one(name)
        data = detail(table_id)
        ids = {c["columnName"]: c["id"] for c in data["columns"]}
        body = update_body(data, templateType=2, treeParentColumnId=ids["parent_id"], treeNameColumnId=ids["user_name"])
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        preview = api("GET", "/infra/codegen/preview", query={"tableId": table_id})
        self.assertEqual(preview["code"], 0, preview)
        index = next(f["code"] for f in preview["data"] if f["filePath"].endswith("/index.vue"))
        self.assertIn("handleTree(data, 'id', 'parentId')", index)

    def test_preview_master(self):
        table_id = import_one(new_table("主表"))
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
        preview = api("GET", "/infra/codegen/preview", query={"tableId": table_id})
        self.assertEqual(preview["code"], 0, preview)
        self.assertTrue(any("/components/" in f["filePath"] and f["filePath"].endswith("Form.vue")
                            for f in preview["data"]))
        # 子表单独生成按单表模板
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": sub_id})["code"], 0)
        run_sql(f"UPDATE infra_codegen_column SET deleted = 1 WHERE table_id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}),
                         error(1_001_004_005, "字段义不存在"))

    def run_menu_sql(self, sql):
        if is_postgres():
            # PostgreSQL 分支省略 id、按 lastval() 取菜单编号（与 Java 9be291b8 sql.vm 逐字节相同，Java 产物有同样前提）：
            # 要求 system_menu.id 默认取 system_menu_seq。根 SQL 的表没有默认值，原样执行在第一条 INSERT 报 23502、
            # 整块回滚；按部署前提执行一次 ALTER 后，同一份 SQL 原样执行成功。用例结束时
            # 去掉默认值，库恢复为根 SQL 的状态
            self.assertIn("v_parent_id := lastval();", sql)
            count = "SELECT COUNT(*) FROM system_menu;"
            before = run_sql(count, rewrite=False)
            with self.assertRaises(RuntimeError) as caught:
                run_sql(sql, rewrite=False)
            self.assertIn('null value in column "id"', str(caught.exception))
            self.assertEqual(run_sql(count, rewrite=False), before)
            run_sql("ALTER TABLE system_menu ALTER COLUMN id SET DEFAULT nextval('system_menu_seq');", rewrite=False)
            try:
                run_sql(sql, rewrite=False)
            finally:
                run_sql("ALTER TABLE system_menu ALTER COLUMN id DROP DEFAULT;", rewrite=False)
        else:
            run_sql(sql)

    def test_preview_permission(self):
        tenant = create_tenant("e2e-cgp-" + tag())
        _, _, username, password = granted_user(tenant, ["infra:codegen:query"])
        token = login_token(tenant, username, password)
        for path in ("/infra/codegen/preview", "/infra/codegen/download"):
            self.assertEqual(api("GET", path, query={"tableId": 1}, token=token, tenant_id=tenant), FORBIDDEN, path)
            # 参数校验先于权限
            self.assertEqual(api("GET", path, token=token, tenant_id=tenant), error(400, "请求参数缺失:tableId"), path)
            self.assertEqual(request("GET", "/admin-api" + path + "?tableId=1"), UNAUTHORIZED, path)

    def test_preview_unrepresentable_fields(self):
        # 重复属性按 Java 保留两个字段，大小写不同的属性也分别生成。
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
        with self.subTest(case="重复属性"):
            preview = api("GET", "/infra/codegen/preview", query={"tableId": table_id})
            self.assertEqual(preview["code"], 0, preview)
            query = urllib.parse.urlencode({"tableId": table_id})
            status, headers, payload = request("GET", "/admin-api/infra/codegen/download?" + query,
                                               headers=bearer(root_token(), None), raw=True)
            self.assertEqual((status, headers.get("Content-Type")), (200, "application/zip;charset=UTF-8"))
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                self.assertIsNone(archive.testzip())
                for item in preview["data"]:
                    self.assertEqual(archive.read(item["filePath"]).decode("utf-8"), item["code"])
        for column in body["columns"]:
            if column["columnName"] == "v_second":
                column["javaField"] = "sharedPrice2"
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        preview = api("GET", "/infra/codegen/preview", query={"tableId": table_id})
        self.assertEqual(preview["code"], 0, preview)
        generated = {item["filePath"]: item["code"] for item in preview["data"]}
        client = next(code for path, code in generated.items() if path.endswith("/index.ts"))
        for field in ("sharedPrice", "sharedPrice2", "priceTag", "PriceTag"):
            self.assertIn(field, client)
            for path, code in generated.items():
                if path.endswith(".dto.ts"):
                    self.assertIn(f"  {field}!: string | null;", code)


if __name__ == "__main__":
    unittest.main()
