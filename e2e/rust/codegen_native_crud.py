"""代码生成 Rust 原生后端验收第二段：服务是接入了生成代码后编译的临时副本（由 e2e/rust/codegen_native.sh 调用，
文件名不匹配 test_*.py，常规 run.sh 不运行）。

探测表与生成的菜单 SQL 由 run.sh --init-sql-dir 在服务启动前执行。只经 HTTP 读写生成的接口，库内状态用 SQL 核对：
- 权限码：没有菜单的角色 403；只授予查询按钮的角色可查询、不能新增；参数校验先于权限码（400）。
- 租户：新增写当前租户；别的租户的行查不到、改删报不存在且库内不变。
- 逻辑删除：删除后 deleted = 1、查不到；没有 deleted 列的表物理删除。
- 业务主键 order_no：响应字段 orderNo；MySQL 照写请求的主键，PostgreSQL 取 infra_demo_order_seq。
- 原生 DATE：响应为 Java LocalDate 的 [2000,1,2]；请求收字符串、数组与纪元日；分页 BETWEEN 与等值查询。
- LocalDateTime：表单毫秒、ISO 与空格分隔时间的请求体，响应毫秒及分页时间范围。
- 标记表（infra_demo_flag）：deleted 为布尔列（MySQL tinyint(1)、PostgreSQL boolean），tenant_id、updater、update_time
  的 javaField 改了名、物理列 updater 在 creator 之前：新增写租户与两个审计人，修改写 updater、update_time，
  查询与逻辑删除可用，别的租户的行不受影响。
- 导出 Excel：分页参数先校验再判 export 权限码（只授查询按钮的 403、只授导出按钮的可导出），条件同分页、不分页，
  只含本租户未删除的行，表头与单元格类型按 RespVO 的字段类型，访问日志操作类型为导出。
- 别名表（infra_demo_alias）：javaField 改成 foo_bar、foo__bar 等撞名的一组，JSON 名照配置、各写各的列。
"""

import io
import secrets
import time
import unittest
import zipfile
from urllib.parse import quote, quote_plus
from xml.etree import ElementTree

from e2e_support import bcrypt_hash, create_tenant, is_postgres, request, root_admin, run_sql, sql_string
from test_auth_login import login
from test_system_excel_roundtrip import _column

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def read_export(content):
    """解析导出的 xlsx：(sheet 名列表, 第一个 sheet 的行)。单元格为 {列下标: (类型, 值, 数字格式)}，类型 s 文本、
    n 数值、b 布尔；没写的单元格（null）不出现。"""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = [s.get("name") for s in ElementTree.fromstring(archive.read("xl/workbook.xml")).iter(f"{{{_NS['m']}}}sheet")]
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            for item in ElementTree.fromstring(archive.read("xl/sharedStrings.xml")).findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in item.iter(f"{{{_NS['m']}}}t")))
        styles = ElementTree.fromstring(archive.read("xl/styles.xml"))
        codes = {f.get("numFmtId"): f.get("formatCode") for f in styles.iter(f"{{{_NS['m']}}}numFmt")}
        xfs = [xf.get("numFmtId") for xf in styles.find("m:cellXfs", _NS).findall("m:xf", _NS)]
        rows = []
        for row in ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml")).findall("m:sheetData/m:row", _NS):
            cells = {}
            for cell in row.findall("m:c", _NS):
                kind, value = cell.get("t", "n"), cell.find("m:v", _NS)
                text = "".join(t.text or "" for t in cell.iter(f"{{{_NS['m']}}}t"))
                fmt = codes.get(xfs[int(cell.get("s", "0"))], "General")
                if kind == "s":
                    cells[_column(cell.get("r"))] = ("s", shared[int(value.text)], fmt)
                elif kind in ("inlineStr", "str"):
                    cells[_column(cell.get("r"))] = ("s", text, fmt)
                elif value is not None:
                    cells[_column(cell.get("r"))] = (kind, value.text, fmt)
            rows.append(cells)
        return names, rows

_ORDER = "/admin-api/infra/demo-order"
_PLAIN = "/admin-api/infra/demo-plain"
_FLAG = "/admin-api/infra/demo-flag"
_ALIAS = "/admin-api/infra/demo-alias"
_NOT_EXISTS = 1_000_000_000


def ok(body):
    assert body["code"] == 0, body
    return body["data"]


def error(body):
    return body["code"], body["msg"]


def create_user(tenant_id, permissions):
    """在租户下建普通角色（只授予给定权限码的菜单）与用户，返回 (用户名, 密码)。"""
    suffix = secrets.token_hex(4)
    username, password = "e2ecg" + suffix, "Pw-" + secrets.token_hex(6)
    run_sql("INSERT INTO system_users (username, password, nickname, status, tenant_id) VALUES "
            f"({sql_string(username)}, {sql_string(bcrypt_hash(password))}, 'e2e', 0, {tenant_id});")
    user_id = run_sql(f"SELECT id FROM system_users WHERE username = {sql_string(username)};")[0][0]
    code = "e2e_cg_" + suffix
    run_sql("INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) "
            f"VALUES ('e2e 代码生成', '{code}', 0, 1, '', 0, 2, {tenant_id});")
    role_id = run_sql(f"SELECT id FROM system_role WHERE code = '{code}';")[0][0]
    run_sql(f"INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES ({user_id}, {role_id}, {tenant_id});")
    for permission in permissions:
        menu_id = run_sql(f"SELECT id FROM system_menu WHERE permission = '{permission}' AND deleted = 0;")[0][0]
        run_sql(f"INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES ({role_id}, {menu_id}, {tenant_id});")
    return username, password


class CodegenNativeCrud(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        root = root_admin()
        cls.tenant_id = root["tenant_id"]
        cls.headers = {"tenant-id": cls.tenant_id, "Authorization": "Bearer " + ok(login())["accessToken"]}
        # 普通角色：建好菜单授权后再登录、请求（权限缓存从第一次请求开始）
        none = create_user(cls.tenant_id, [])
        query = create_user(cls.tenant_id, ["infra:demo-order:query"])
        export = create_user(cls.tenant_id, ["infra:demo-order:export"])
        cls.none_headers = cls.bearer(*none)
        cls.query_headers = cls.bearer(*query)
        cls.export_headers = cls.bearer(*export)
        cls.other_tenant = create_tenant("e2e-cg-other-" + secrets.token_hex(4))

    @classmethod
    def bearer(cls, username, password):
        token = ok(login(username, password))["accessToken"]
        return {"tenant-id": cls.tenant_id, "Authorization": "Bearer " + token}

    def call(self, method, path, body=None, headers=None):
        return request(method, path, headers=headers or self.headers, body=body)

    def row(self, order_no):
        # MySQL 的 bit(1) 在命令行里是原始字节，转成整数读
        rows = run_sql("SELECT title, status, ship_date, tenant_id, creator, updater, CAST(deleted AS SIGNED), amount, "
                       "buyer_id "
                       f"FROM infra_demo_order WHERE order_no = {order_no};")
        return rows[0] if rows else None

    def test_permissions(self):
        body = {"title": "权限", "status": 1}
        # 没有菜单：参数校验先于权限码，合法请求 403
        self.assertEqual(error(self.call("POST", f"{_ORDER}/create", {"status": 1}, self.none_headers)),
                         (400, "请求参数不正确:订单标题不能为空"))
        self.assertEqual(error(self.call("POST", f"{_ORDER}/create", body, self.none_headers)),
                         (403, "没有该操作权限"))
        self.assertEqual(error(self.call("GET", f"{_ORDER}/page?pageNo=1&pageSize=10", headers=self.none_headers)),
                         (403, "没有该操作权限"))
        self.assertEqual(error(self.call("DELETE", f"{_ORDER}/delete", headers=self.none_headers)),
                         (400, "请求参数缺失:id"))
        self.assertEqual(error(self.call("DELETE", f"{_ORDER}/delete?id=1", headers=self.none_headers)),
                         (403, "没有该操作权限"))
        # 只有查询按钮：分页、详情可用，新增、删除 403
        self.assertEqual(ok(self.call("GET", f"{_ORDER}/page?pageNo=1&pageSize=10&title={quote('不存在的标题')}",
                                      headers=self.query_headers))["total"], 0)
        self.assertIsNone(ok(self.call("GET", f"{_ORDER}/get?id=99999999", headers=self.query_headers)))
        self.assertEqual(error(self.call("POST", f"{_ORDER}/create", body, self.query_headers)),
                         (403, "没有该操作权限"))
        self.assertEqual(error(self.call("DELETE", f"{_ORDER}/delete-list?ids=1", headers=self.query_headers)),
                         (403, "没有该操作权限"))
        self.assertEqual(error(self.call("GET", f"{_PLAIN}/page?pageNo=1&pageSize=10", headers=self.query_headers)),
                         (403, "没有该操作权限"))

    def test_order_crud(self):
        root = root_admin()
        create = {"title": "日期订单", "status": 2, "shipDate": "2000-01-02", "paid": True, "amount": 12.5,
                  "buyerId": 9007199254740993, "type": "A", "remark": "备注"}
        order_no = int(ok(self.call("POST", f"{_ORDER}/create", create)))
        self.assertEqual(self.row(order_no), ["日期订单", "2", "2000-01-02", str(self.tenant_id), str(root["user_id"]),
                                              str(root["user_id"]), "0", "12.5", "9007199254740993"])
        got = ok(self.call("GET", f"{_ORDER}/get?id={order_no}"))
        self.assertEqual(got["orderNo"], order_no)
        self.assertEqual(got["shipDate"], [2000, 1, 2])
        self.assertEqual((got["title"], got["status"], got["paid"], got["amount"], got["type"]),
                         ("日期订单", 2, True, 12.5, "A"))
        self.assertEqual(got["buyerId"], "9007199254740993")
        self.assertIsInstance(got["createTime"], int)
        self.assertNotIn("tenantId", got)
        self.assertNotIn("id", got)

        # 请求的日期：数组、纪元日与字符串同值；不合法的文本 400，空串为 null
        second = int(ok(self.call("POST", f"{_ORDER}/create", {"title": "数组日期", "status": 0, "shipDate": [2000, 1, 2]})))
        third = int(ok(self.call("POST", f"{_ORDER}/create", {"title": "纪元日", "status": 0, "shipDate": 10958})))
        for number in (second, third):
            self.assertEqual(ok(self.call("GET", f"{_ORDER}/get?id={number}"))["shipDate"], [2000, 1, 2])
        self.assertEqual(error(self.call("POST", f"{_ORDER}/create", {"title": "x", "status": 0, "shipDate": "2000-13-01"})),
                         (400, "请求参数类型错误:2000-13-01"))
        blank = int(ok(self.call("POST", f"{_ORDER}/create", {"title": "无日期", "status": 0, "shipDate": ""})))
        self.assertIsNone(ok(self.call("GET", f"{_ORDER}/get?id={blank}"))["shipDate"])

        # 业务主键：MySQL 照写请求的 orderNo，PostgreSQL 取序列
        explicit = int(ok(self.call("POST", f"{_ORDER}/create", {"orderNo": 880001, "title": "指定主键", "status": 0})))
        if is_postgres():
            self.assertNotEqual(explicit, 880001)
            self.assertEqual(run_sql("SELECT last_value FROM infra_demo_order_seq;"), [[str(explicit)]])
        else:
            self.assertEqual(explicit, 880001)
        self.assertEqual(self.row(explicit)[0], "指定主键")

        # 分页：日期 BETWEEN（Java @DateTimeFormat 的逗号形式与下标形式）、LIKE、>=、按主键倒序
        page = ok(self.call("GET", f"{_ORDER}/page?pageNo=1&pageSize=10&shipDate=2000-01-02%2000:00:00,2000-01-02%2023:59:59"))
        self.assertEqual([item["orderNo"] for item in page["list"]], sorted([order_no, second, third], reverse=True))
        self.assertTrue(all(item["shipDate"] == [2000, 1, 2] for item in page["list"]))
        page = ok(self.call("GET", f"{_ORDER}/page?pageNo=1&pageSize=10&shipDate%5B0%5D=2000-01-03%2000:00:00"))
        self.assertEqual(page["total"], 0)
        page = ok(self.call("GET", f"{_ORDER}/page?pageNo=1&pageSize=10&title=%E6%97%A5%E6%9C%9F&amount=12"))
        self.assertEqual([item["orderNo"] for item in page["list"]], [order_no])
        body = self.call("GET", f"{_ORDER}/page?pageNo=1&pageSize=10&shipDate=bad")
        self.assertEqual(body["code"], 400)
        self.assertEqual(body["msg"], "请求参数不正确:Failed to convert property value of type 'java.lang.String' to "
                         "required type 'java.time.LocalDate[]' for property 'shipDate'; Failed to convert from type "
                         "[java.lang.String] to type [java.time.LocalDate] for value [bad]")

        # 修改：为空的字段不更新，主键为空与不存在都报不存在
        self.assertTrue(ok(self.call("PUT", f"{_ORDER}/update", {"orderNo": order_no, "title": "改名", "status": 3,
                                                                  "shipDate": [2001, 2, 3]})))
        row = self.row(order_no)
        self.assertEqual(row[:3], ["改名", "3", "2001-02-03"])
        self.assertEqual(row[7:], ["12.5", "9007199254740993"])
        self.assertEqual(error(self.call("PUT", f"{_ORDER}/update", {"title": "x", "status": 0})),
                         (_NOT_EXISTS, "演示订单不存在"))
        self.assertEqual(error(self.call("PUT", f"{_ORDER}/update", {"orderNo": 99999999, "title": "x", "status": 0})),
                         (_NOT_EXISTS, "演示订单不存在"))
        self.assertEqual(error(self.call("PUT", f"{_ORDER}/update", {"orderNo": order_no, "status": 0})),
                         (400, "请求参数不正确:订单标题不能为空"))

        # 租户：别的租户的行查不到，改删报不存在且库内不变
        # INSERT … SELECT：e2e_support 的 PostgreSQL 改写器只给 VALUES 形式补 id，此表主键是 order_no
        run_sql("INSERT INTO infra_demo_order (order_no, title, status, ship_date, tenant_id) "
                f"SELECT 990001, '别的租户', 0, DATE '2000-01-02', {self.other_tenant};")
        self.assertIsNone(ok(self.call("GET", f"{_ORDER}/get?id=990001")))
        page = ok(self.call("GET", f"{_ORDER}/page?pageNo=1&pageSize=100"))
        self.assertNotIn(990001, [item["orderNo"] for item in page["list"]])
        self.assertEqual(error(self.call("PUT", f"{_ORDER}/update", {"orderNo": 990001, "title": "越权", "status": 1})),
                         (_NOT_EXISTS, "演示订单不存在"))
        self.assertEqual(error(self.call("DELETE", f"{_ORDER}/delete?id=990001")), (_NOT_EXISTS, "演示订单不存在"))
        self.assertTrue(ok(self.call("DELETE", f"{_ORDER}/delete-list?ids=990001")))
        self.assertEqual(self.row(990001)[:2] + [self.row(990001)[6]], ["别的租户", "0", "0"])

        # 逻辑删除：单删先校验存在，批删不校验；删除后 deleted = 1、查不到
        self.assertTrue(ok(self.call("DELETE", f"{_ORDER}/delete?id={order_no}")))
        self.assertEqual(self.row(order_no)[6], "1")
        self.assertIsNone(ok(self.call("GET", f"{_ORDER}/get?id={order_no}")))
        self.assertEqual(error(self.call("DELETE", f"{_ORDER}/delete?id={order_no}")), (_NOT_EXISTS, "演示订单不存在"))
        self.assertTrue(ok(self.call("DELETE", f"{_ORDER}/delete-list?ids={second},{third}")))
        self.assertEqual([self.row(n)[6] for n in (second, third)], ["1", "1"])
        page = ok(self.call("GET", f"{_ORDER}/page?pageNo=1&pageSize=10&shipDate=2000-01-01%2000:00:00,2001-12-31%2000:00:00"))
        self.assertEqual(page["total"], 0)

    def export(self, path, filename, headers=None):
        status, response_headers, content = request("GET", path, headers=headers or self.headers, raw=True)
        self.assertEqual(status, 200, content[:300])
        self.assertEqual(response_headers["Content-Type"], "application/vnd.ms-excel;charset=UTF-8", content[:300])
        self.assertEqual(response_headers["Content-Disposition"], "attachment;filename=" + quote_plus(filename))
        names, rows = read_export(content)
        self.assertEqual(names, ["数据"])
        return rows

    def test_dictionary_export(self):
        """System 与 Infra 下载的模块都通过字典来源把状态值导出为文本标签。"""
        for path, filename, field, body in [
            ("/admin-api/system/demo-state", "演示状态.xls", "status", {"status": 0}),
            (_ALIAS, "演示别名.xls", "foo__bar", {"foo_bar": "字典导出", "foo__bar": 1}),
        ]:
            with self.subTest(path=path):
                row_id = int(ok(self.call("POST", f"{path}/create", body)))
                try:
                    rows = self.export(f"{path}/export-excel?{field}={body[field]}", filename)
                    self.assertEqual(len(rows), 2)
                    status = next(i for i, cell in rows[0].items() if cell[1] == "状态")
                    self.assertEqual(rows[1][0][:2], ("s", str(row_id)))
                    self.assertEqual(rows[1][status][:2], ("s", ["开启", "关闭"][body[field]]))
                finally:
                    ok(self.call("DELETE", f"{path}/delete?id={row_id}"))

    def test_order_export(self):
        """导出 Excel（Java controller.vm exportXxxExcel + RespVO 的 @ExcelProperty）：参数先校验再判 export 权限码、
        同分页条件不分页、按主键倒序、只含本租户未删除的行；单元格按字段类型（Fesod 2.1.0 实测，见 DIFF.md）。"""
        marker = "导出" + secrets.token_hex(3)
        first = int(ok(self.call("POST", f"{_ORDER}/create", {
            "title": marker + "甲", "status": 1, "shipDate": "2000-01-02", "paid": True, "amount": 12.5,
            "buyerId": 9007199254740993, "type": "A", "remark": "备注"})))
        second = int(ok(self.call("POST", f"{_ORDER}/create", {"title": marker + "乙", "status": 0})))
        ok(self.call("POST", f"{_ORDER}/create", {"title": "无关" + marker[::-1], "status": 0}))
        run_sql("INSERT INTO infra_demo_order (order_no, title, status, tenant_id) "
                f"SELECT 990101, {sql_string(marker + '别的租户')}, 0, {self.other_tenant};")
        path = f"{_ORDER}/export-excel?pageNo=1&pageSize=1&title={quote(marker)}"

        # 权限：分页参数先校验（400），再判 export 权限码；只有查询按钮的不能导出，只有导出按钮的可以
        self.assertEqual(error(self.call("GET", f"{_ORDER}/export-excel?pageSize=0", headers=self.none_headers)),
                         (400, "请求参数不正确:每页条数最小值为 1"))
        self.assertEqual(error(self.call("GET", path, headers=self.none_headers)), (403, "没有该操作权限"))
        self.assertEqual(error(self.call("GET", path, headers=self.query_headers)), (403, "没有该操作权限"))
        self.assertEqual(error(self.call("GET", f"{_ORDER}/page?pageNo=1&pageSize=1", headers=self.export_headers)),
                         (403, "没有该操作权限"))
        self.assertEqual(error(self.call("GET", f"{_ORDER}/export-excel?pageSize=201")),
                         (400, "请求参数不正确:每页条数最大值为 200"))

        rows = self.export(path, "演示订单.xls", self.export_headers)
        got = ok(self.call("GET", f"{_ORDER}/get?id={first}"))
        comments = {"orderNo": "订单编号", "title": "订单标题", "status": "订单状态", "shipDate": "发货日期",
                    "paid": "是否付款", "amount": "订单金额", "buyerId": "买家编号", "type": "订单类型", "remark": "备注",
                    "createTime": "创建时间"}
        # 表头：RespVO 字段（与详情响应同序）的列注释；pageSize 不生效，别的租户与不匹配的行不在
        self.assertEqual([rows[0][i][1] for i in sorted(rows[0])], [comments[key] for key in got])
        self.assertEqual([r[0][1] for r in rows[1:]], [str(second), str(first)])
        column = {key: index for index, key in enumerate(got)}
        full = rows[2]
        self.assertEqual(full[column["orderNo"]][:2], ("s", str(first)))  # Long 写文本
        self.assertEqual(full[column["title"]][:2], ("s", marker + "甲"))
        self.assertEqual(full[column["status"]][:2], ("n", "1"))
        self.assertEqual(full[column["shipDate"]], ("n", "36527", "yyyy-MM-dd"))
        self.assertEqual(full[column["paid"]][:2], ("b", "1"))
        self.assertEqual(full[column["amount"]][:2], ("n", "12.5"))
        self.assertEqual(full[column["buyerId"]][:2], ("s", "9007199254740993"))
        self.assertEqual(full[column["createTime"]][0], "n")
        self.assertEqual(full[column["createTime"]][2], r"yyyy\-mm\-dd\ hh:mm:ss")
        # null 字段不写单元格
        self.assertEqual(sorted(rows[1]), sorted(column[k] for k in ("orderNo", "title", "status", "createTime")))

        # 条件：日期 BETWEEN、>= 与分页一致；逻辑删除后不导出
        rows = self.export(f"{path}&shipDate=2000-01-02%2000:00:00,2000-01-02%2023:59:59&amount=12", "演示订单.xls")
        self.assertEqual([r[0][1] for r in rows[1:]], [str(first)])
        self.assertTrue(ok(self.call("DELETE", f"{_ORDER}/delete?id={first}")))
        rows = self.export(path, "演示订单.xls")
        self.assertEqual([r[0][1] for r in rows[1:]], [str(second)])

        # 访问日志的操作类型为导出（5），异步写入
        operate = None
        for _ in range(50):
            found = run_sql("SELECT operate_type FROM infra_api_access_log "
                            f"WHERE request_url = '{_ORDER}/export-excel' AND result_code = 0 ORDER BY id DESC;")
            if found:
                operate = found[0][0]
                break
            time.sleep(0.2)
        self.assertEqual(operate, "5")

    def flag_row(self, flag_id):
        # 布尔 deleted 两库都按条件读成 0/1（PostgreSQL boolean 不能 CAST 成整数比较）
        rows = run_sql("SELECT name, tenant_id, creator, updater, update_time, CASE WHEN deleted THEN 1 ELSE 0 END "
                       f"FROM infra_demo_flag WHERE id = {flag_id};")
        return rows[0] if rows else None

    def test_flag_crud(self):
        root = root_admin()
        user = str(root["user_id"])
        self.assertEqual(error(self.call("POST", f"{_FLAG}/create", {})), (400, "请求参数不正确:名称不能为空"))
        flag_id = int(ok(self.call("POST", f"{_FLAG}/create", {"name": "标记甲"})))
        other_id = int(ok(self.call("POST", f"{_FLAG}/create", {"name": "标记乙"})))
        row = self.flag_row(flag_id)
        self.assertEqual(row[:4] + [row[5]], ["标记甲", str(self.tenant_id), user, user, "0"])
        got = ok(self.call("GET", f"{_FLAG}/get?id={flag_id}"))
        self.assertEqual((got["id"], got["name"]), (flag_id, "标记甲"))
        self.assertIsInstance(got["createTime"], int)
        for field in ("workspaceId", "changedBy", "changedAt", "tenantId", "deleted"):
            self.assertNotIn(field, got)
        page = ok(self.call("GET", f"{_FLAG}/page?pageNo=1&pageSize=10&name=%E6%A0%87%E8%AE%B0"))
        self.assertEqual([item["id"] for item in page["list"]], [other_id, flag_id])

        # 修改：updater、update_time 由服务写（先在库里摆成旧值）
        run_sql(f"UPDATE infra_demo_flag SET updater = '', update_time = TIMESTAMP '2000-01-01 00:00:00' WHERE id = {flag_id};")
        self.assertTrue(ok(self.call("PUT", f"{_FLAG}/update", {"id": flag_id, "name": "标记丙"})))
        row = self.flag_row(flag_id)
        self.assertEqual(row[:4], ["标记丙", str(self.tenant_id), user, user])
        self.assertFalse(row[4].startswith("2000-01-01"), row)

        # 别的租户的行：查不到，改删报不存在，批删不影响
        run_sql(f"INSERT INTO infra_demo_flag (id, name, tenant_id) SELECT 990002, '别的租户', {self.other_tenant};")
        self.assertIsNone(ok(self.call("GET", f"{_FLAG}/get?id=990002")))
        self.assertEqual(error(self.call("PUT", f"{_FLAG}/update", {"id": 990002, "name": "越权"})),
                         (_NOT_EXISTS, "演示标记不存在"))
        self.assertEqual(error(self.call("DELETE", f"{_FLAG}/delete?id=990002")), (_NOT_EXISTS, "演示标记不存在"))
        self.assertTrue(ok(self.call("DELETE", f"{_FLAG}/delete-list?ids=990002")))
        self.assertEqual(self.flag_row(990002)[:2] + [self.flag_row(990002)[5]], ["别的租户", str(self.other_tenant), "0"])

        # 逻辑删除：deleted 置为真、查不到，另一行照常
        self.assertTrue(ok(self.call("DELETE", f"{_FLAG}/delete?id={flag_id}")))
        self.assertEqual(self.flag_row(flag_id)[5], "1")
        self.assertIsNone(ok(self.call("GET", f"{_FLAG}/get?id={flag_id}")))
        self.assertEqual(error(self.call("DELETE", f"{_FLAG}/delete?id={flag_id}")), (_NOT_EXISTS, "演示标记不存在"))
        page = ok(self.call("GET", f"{_FLAG}/page?pageNo=1&pageSize=10"))
        self.assertEqual([item["id"] for item in page["list"]], [other_id])
        # 导出：同样只含本租户未删除的行（布尔 deleted、改名后的租户字段）
        rows = self.export(f"{_FLAG}/export-excel", "演示标记.xls")
        self.assertEqual([rows[0][i][1] for i in sorted(rows[0])], ["编号", "名称", "创建时间"])
        self.assertEqual([(r[0][1], r[1][1]) for r in rows[1:]], [(str(other_id), "标记乙")])
        self.assertTrue(ok(self.call("DELETE", f"{_FLAG}/delete-list?ids={other_id}")))
        self.assertEqual(self.flag_row(other_id)[5], "1")
        self.assertEqual(ok(self.call("GET", f"{_FLAG}/page?pageNo=1&pageSize=10"))["total"], 0)

    def test_plain_crud(self):
        self.assertEqual(error(self.call("POST", f"{_PLAIN}/create", {"name": "无日期"})),
                         (400, "请求参数不正确:到访日期不能为空"))
        # Vue3 value-format="x" 的毫秒字符串适用于时间戳反序列化器。LocalDate 按 Jackson 读日期。
        midnight = 946742400000  # 2000-01-02 00:00:00，服务时区 Asia/Shanghai
        self.assertEqual(error(self.call("POST", f"{_PLAIN}/create", {"visitDate": str(midnight)}))[0], 400)
        plain_id = int(ok(self.call("POST", f"{_PLAIN}/create",
                                   {"name": "到访", "visitDate": [2000, 1, 2], "arrivedAt": str(midnight)})))
        got = ok(self.call("GET", f"{_PLAIN}/get?id={plain_id}"))
        self.assertEqual(got, {"id": plain_id, "name": "到访", "visitDate": [2000, 1, 2], "arrivedAt": midnight})
        for day, total in (("2000-01-02", 1), ("2000-01-03", 0)):
            time_range = quote(f"{day} 00:00:00,{day} 23:59:59")
            page = ok(self.call("GET", f"{_PLAIN}/page?pageNo=1&pageSize=10&arrivedAt={time_range}"))
            self.assertEqual(page["total"], total)
        page = ok(self.call("GET", f"{_PLAIN}/page?pageNo=1&pageSize=10&visitDate=2000-01-02"))
        self.assertEqual(page["list"], [got])
        self.assertEqual(ok(self.call("GET", f"{_PLAIN}/page?pageNo=1&pageSize=10&visitDate=2000-01-03"))["total"], 0)
        for value in ("2000-01-02T00:00:01", "2000-01-02 00:00:01", midnight + 1000):
            self.assertTrue(ok(self.call("PUT", f"{_PLAIN}/update",
                                         {"id": plain_id, "visitDate": "2000-01-05", "arrivedAt": value})))
            self.assertEqual(ok(self.call("GET", f"{_PLAIN}/get?id={plain_id}"))["arrivedAt"], midnight + 1000)
        self.assertEqual(run_sql(f"SELECT name, visit_date, arrived_at FROM infra_demo_plain WHERE id = {plain_id};"),
                         [["到访", "2000-01-05", "2000-01-02 00:00:01"]])
        # 没有 deleted 列：物理删除
        self.assertTrue(ok(self.call("DELETE", f"{_PLAIN}/delete?id={plain_id}")))
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM infra_demo_plain WHERE id = {plain_id};"), [["0"]])
        self.assertEqual(error(self.call("DELETE", f"{_PLAIN}/delete?id={plain_id}")), (_NOT_EXISTS, "演示到访不存在"))

    def alias_row(self, alias_id):
        return run_sql("SELECT title, status, quantity, price, remark__text FROM infra_demo_alias "
                       f"WHERE id = {alias_id};")[0]

    def test_alias_crud(self):
        """生成配置改名后撞名的字段（foo_bar、foo__bar 落到同一个 Rust 字段名与列枚举名）：JSON 名照配置，
        各写各的列（title、status、quantity、price、remark__text），读回、分页条件与修改都不串列。"""
        body = {"foo_bar": "甲", "foo__bar": 3, "fooBar2": 7, "ordinaryPrice": 1200, "remarkText": "备注甲"}
        alias_id = int(ok(self.call("POST", f"{_ALIAS}/create", body)))
        self.assertEqual(self.alias_row(alias_id), ["甲", "3", "7", "1200", "备注甲"])
        got = ok(self.call("GET", f"{_ALIAS}/get?id={alias_id}"))
        self.assertEqual(got, dict(body, id=alias_id))
        other = int(ok(self.call("POST", f"{_ALIAS}/create", {"foo_bar": "乙", "foo__bar": 4, "fooBar2": 3})))
        page = ok(self.call("GET", f"{_ALIAS}/page?pageNo=1&pageSize=10&foo_bar={quote('甲')}&foo__bar=3"))
        self.assertEqual(page["list"], [got])
        # foo__bar 的条件落在 status 列（甲的 quantity 是 7、乙的 quantity 是 3）
        page = ok(self.call("GET", f"{_ALIAS}/page?pageNo=1&pageSize=10&foo__bar=3"))
        self.assertEqual([r["id"] for r in page["list"]], [alias_id])
        self.assertEqual(ok(self.call("GET", f"{_ALIAS}/page?pageNo=1&pageSize=10&foo__bar=4"))["list"][0]["id"],
                         other)
        update = {"id": alias_id, "foo_bar": "丙", "foo__bar": 5, "fooBar2": 8, "ordinaryPrice": 1300,
                  "remarkText": "备注丙"}
        self.assertTrue(ok(self.call("PUT", f"{_ALIAS}/update", update)))
        self.assertEqual(self.alias_row(alias_id), ["丙", "5", "8", "1300", "备注丙"])
        self.assertEqual(ok(self.call("GET", f"{_ALIAS}/get?id={alias_id}")), update)
        self.assertEqual(self.alias_row(other)[:3], ["乙", "4", "3"])
        self.assertTrue(ok(self.call("DELETE", f"{_ALIAS}/delete?id={alias_id}")))
        self.assertTrue(ok(self.call("DELETE", f"{_ALIAS}/delete?id={other}")))
        self.assertEqual(run_sql("SELECT COUNT(*) FROM infra_demo_alias;"), [["0"]])
