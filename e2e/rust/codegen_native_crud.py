"""代码生成 Rust 原生后端验收第二段：服务是接入了生成代码后编译的临时副本（由 e2e/rust/codegen_native.sh 调用，
文件名不匹配 test_*.py，常规 run.sh 不运行）。

探测表与生成的菜单 SQL 由 run.sh --init-sql-dir 在服务启动前执行。只经 HTTP 读写生成的接口，库内状态用 SQL 核对：
- 权限码：没有菜单的角色 403；只授予查询按钮的角色可查询、不能新增；参数校验先于权限码（400）。
- 租户：新增写当前租户；别的租户的行查不到、改删报不存在且库内不变。
- 逻辑删除：删除后 deleted = 1、查不到；没有 deleted 列的表物理删除。
- 业务主键 order_no：响应字段 orderNo；MySQL 照写请求的主键，PostgreSQL 取 infra_demo_order_seq。
- 原生 DATE：响应为 Java LocalDate 的 [2000,1,2]；请求收字符串、数组与纪元日；分页 BETWEEN 与等值查询。
"""

import secrets
import unittest
from urllib.parse import quote

from e2e_support import bcrypt_hash, create_tenant, is_postgres, request, root_admin, run_sql, sql_string
from test_auth_login import login

_ORDER = "/admin-api/infra/demo-order"
_PLAIN = "/admin-api/infra/demo-plain"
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
        cls.none_headers = cls.bearer(*none)
        cls.query_headers = cls.bearer(*query)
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

    def test_plain_crud(self):
        self.assertEqual(error(self.call("POST", f"{_PLAIN}/create", {"name": "无日期"})),
                         (400, "请求参数不正确:到访日期不能为空"))
        plain_id = int(ok(self.call("POST", f"{_PLAIN}/create", {"name": "到访", "visitDate": [2000, 1, 2]})))
        got = ok(self.call("GET", f"{_PLAIN}/get?id={plain_id}"))
        self.assertEqual(got, {"id": plain_id, "name": "到访", "visitDate": [2000, 1, 2]})
        page = ok(self.call("GET", f"{_PLAIN}/page?pageNo=1&pageSize=10&visitDate=2000-01-02"))
        self.assertEqual(page["list"], [got])
        self.assertEqual(ok(self.call("GET", f"{_PLAIN}/page?pageNo=1&pageSize=10&visitDate=2000-01-03"))["total"], 0)
        self.assertTrue(ok(self.call("PUT", f"{_PLAIN}/update", {"id": plain_id, "visitDate": "2000-01-05"})))
        self.assertEqual(run_sql(f"SELECT name, visit_date FROM infra_demo_plain WHERE id = {plain_id};"),
                         [["到访", "2000-01-05"]])
        # 没有 deleted 列：物理删除
        self.assertTrue(ok(self.call("DELETE", f"{_PLAIN}/delete?id={plain_id}")))
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM infra_demo_plain WHERE id = {plain_id};"), [["0"]])
        self.assertEqual(error(self.call("DELETE", f"{_PLAIN}/delete?id={plain_id}")), (_NOT_EXISTS, "演示到访不存在"))
