"""代码生成预览与下载的 HTTP E2E（PHP 适配）：e2e/go/test_infra_codegen.py 的 test_preview_and_download 断言了 Go 后端
文件（go/internal/...），PHP 生成本仓库风格的 PHP 后端代码代替 Java 代码（php/app/{模块}/{业务}/ 下 8 个文件），
sql/sql.sql 与三个 Vue3 文件与 Java 一致。共用模块里的该用例由 run_tests.py 排除，这里按同样的步骤与断言执行，
只把后端文件的路径与内容断言换成 PHP 的；其余用例（导入、修改、同步、删除、权限）原样跑共用模块。
"""

import io
import unittest
import urllib.parse
import zipfile

import test_infra_codegen as shared
from e2e_support import is_postgres, request, run_sql
from test_auth_login import bearer
from test_system_admin import api, error, ok, root_token, tag

PHP_SUFFIXES = ["DO.php", "SaveReqVO.php", "PageReqVO.php", "Repository.php", "Service.php", "Controller.php",
                "Routes.php", "ErrorCode.php"]


class PhpCodegenPreviewTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        shared.setup_probes()

    def test_preview_and_download(self):
        name = shared.new_table("预览" + tag() + "表")
        table_id = shared.import_one(name)
        data = shared.detail(table_id)
        body = shared.update_body(data, parentMenuId=1)
        body["columns"][2].update(dictType="common_status", htmlType="radio", listOperation=True)
        self.assertEqual(api("PUT", "/infra/codegen/update", body=body), ok(True))
        table = shared.detail(table_id)["table"]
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
        php_name = "X" + simple if simple[:1].isdigit() else simple
        php_dir = f"php/app/{module}/{business}/"
        self.assertEqual([item["filePath"] for item in files], [php_dir + php_name + suffix for suffix in PHP_SUFFIXES] + [
            "sql/sql.sql",
            f"yudao-ui-admin-vue3/src/views/{module}/{business}/index.vue",
            f"yudao-ui-admin-vue3/src/views/{module}/{business}/{simple}Form.vue",
            f"yudao-ui-admin-vue3/src/api/{module}/{business}/index.ts"])
        codes = {item["filePath"]: item["code"] for item in files}
        model = codes[php_dir + php_name + "DO.php"]
        self.assertTrue(model.startswith(f"<?php\n\ndeclare(strict_types=1);\n\nnamespace app\\{module}\\{business};\n"),
                        model)
        self.assertIn(f"public const string TABLE = '{name}';", model)
        self.assertIn(f"'/{module}/", codes[php_dir + php_name + "Routes.php"])
        self.assertIn("v-for=\"dict in getIntDictOptions(DICT_TYPE.COMMON_STATUS)\"",
                      codes[f"yudao-ui-admin-vue3/src/views/{module}/{business}/index.vue"])
        # 生成的菜单 SQL 能执行：一个菜单与五个按钮挂在上级菜单 1 下
        sql = codes["sql/sql.sql"]
        self.assertTrue(sql.startswith("-- 菜单 SQL\nINSERT INTO system_menu("), sql)
        if is_postgres():
            # 主库是 PostgreSQL 时按 Java 模板的 PostgreSQL 分支生成（lastval()），要求 system_menu.id 默认取序列；
            # 根 SQL 的表没有默认值，同共用用例在一个事务里临时加上、执行后去掉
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
            self.assertIsNone(archive.testzip())
            entries = archive.infolist()
            self.assertEqual([entry.filename for entry in entries], [item["filePath"] for item in files])
            self.assertEqual({entry.compress_type for entry in entries}, {zipfile.ZIP_DEFLATED})
            for entry in entries:
                self.assertEqual(archive.read(entry).decode("utf-8"), codes[entry.filename])

        # 缺参、表不存在、字段不存在；数据源不存在为系统异常；首版之外的前端与模板类型为功能未实现
        self.assertEqual(api("GET", "/infra/codegen/preview"), error(400, "请求参数缺失:tableId"))
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": 987654321}), shared.TABLE_NOT_EXISTS)
        self.assertEqual(api("GET", "/infra/codegen/download", query={"tableId": 987654321}), shared.TABLE_NOT_EXISTS)
        run_sql(f"UPDATE infra_codegen_table SET data_source_config_id = 987654321 WHERE id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}), shared.SYSTEM_ERROR)
        run_sql(f"UPDATE infra_codegen_table SET data_source_config_id = 0, front_type = 30 WHERE id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}), shared.NOT_IMPLEMENTED)
        run_sql(f"UPDATE infra_codegen_table SET front_type = 20, template_type = 2 WHERE id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}), shared.NOT_IMPLEMENTED)
        run_sql(f"UPDATE infra_codegen_table SET template_type = 10 WHERE id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}),
                         error(1_001_004_012, "主表生成代码失败，原因：它没有子表"))
        sub_id = shared.import_one(shared.new_table("子表"))
        run_sql(f"UPDATE infra_codegen_table SET template_type = 15, master_table_id = {table_id}, "
                f"sub_join_column_id = 1 WHERE id = {sub_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}),
                         error(1_001_004_011, f"子表的字段(id={sub_id})不存在，请检查"))
        join_id = shared.detail(sub_id)["columns"][0]["id"]
        run_sql(f"UPDATE infra_codegen_table SET sub_join_column_id = {join_id} WHERE id = {sub_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}), shared.NOT_IMPLEMENTED)
        # 子表单独生成按单表模板
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": sub_id})["code"], 0)
        run_sql(f"UPDATE infra_codegen_column SET deleted = 1 WHERE table_id = {table_id};")
        self.assertEqual(api("GET", "/infra/codegen/preview", query={"tableId": table_id}),
                         error(1_001_004_005, "字段义不存在"))


if __name__ == "__main__":
    unittest.main()
