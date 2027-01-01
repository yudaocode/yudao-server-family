"""System 通知公告的 HTTP E2E（主实例）：增删改查、请求体校验、按租户隔离与删除审计，以及推送（/system/notice/push）
经 WebSocket 发给本租户管理员的权限、transport 与公告校验（推送内容的字段顺序见 test_infra_websocket，SSE 推送见
test_infra_sse）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- NoticeController（权限 system:notice:create/update/delete/query；get 不存在时 data 为 null）
- NoticeSaveReqVO（@NotBlank「公告标题不能为空」、@Size(max=50)「公告标题不能超过50个字符」、@NotNull「公告类型不能为空」）
- NoticeServiceImpl（create 为 BeanUtils.toBean 后 insert：id 照写、null 字段不写；update 先校验存在（id 为 null 时跳过）、
  updateById 只写非 null 字段；delete 先校验存在再 deleteById；deleteList 直接 deleteByIds）
- NoticeMapper#selectPage（title 模糊、status 相等、id 倒序）；system_notice 的列默认值（status 0，content 没有默认值）
- ErrorCodeConstants.NOTICE_NOT_FOUND（1_002_008_001「当前通知公告不存在」）
"""

import json
import unittest

from e2e_support import create_tenant, is_postgres, is_sqlserver, run_sql
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, api, count, error, granted_user, invalid, login_token, ok, tag
from ws_support import connect, new_admin, websocket_enabled

NOT_FOUND = error(1_002_008_001, "当前通知公告不存在")


def notice_row(notice_id):
    return run_sql("SELECT title, type, content, status, creator, updater, deleted + 0, tenant_id FROM system_notice "
                   f"WHERE id = {notice_id};")


class NoticeTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tenant = create_tenant("e2e-notice-" + tag())
        _, _, username, password = granted_user(self.tenant, [
            "system:notice:create", "system:notice:update", "system:notice:delete", "system:notice:query"])
        self.token = login_token(self.tenant, username, password)
        self.user_id = run_sql(f"SELECT id FROM system_users WHERE username = '{username}';")[0][0]

    def call(self, method, path, body=None, query=None, token=None, tenant=None):
        return api(method, "/system/notice" + path, body, token=token or self.token, tenant_id=tenant or self.tenant,
                   query=query)

    def test_validation(self):
        cases = (
            ({"type": 1, "content": "c"}, "公告标题不能为空"),
            ({"title": " \t", "type": 1, "content": "c"}, "公告标题不能为空"),
            ({"title": "x" * 51, "type": 1, "content": "c"}, "公告标题不能超过50个字符"),
            ({"title": "标题", "content": "c"}, "公告类型不能为空"),
        )
        for body, message in cases:
            with self.subTest(body=body):
                self.assertEqual(self.call("POST", "/create", body), invalid(message))
                self.assertEqual(self.call("PUT", "/update", {**body, "id": 1}), invalid(message))
        # 50 个字符（含增补平面字符按两个 UTF-16 码元计）为上限
        self.assertEqual(self.call("POST", "/create", {"title": "😀" * 26, "type": 1, "content": "c"}),
                         invalid("公告标题不能超过50个字符"))
        self.assertEqual(self.call("POST", "/create", {"title": "😀" * 25, "type": 1, "content": "c"})["code"], 0)

    def test_create_get_update_page(self):
        marker = "e2e 公告 " + tag()
        created = self.call("POST", "/create", {"title": marker, "type": 1, "content": "<p>正文</p>"})
        self.assertEqual(created["code"], 0, created)
        notice_id = created["data"]
        # status 为 null 不写，取列默认值 0；审计列为当前用户，租户为请求的租户
        self.assertEqual(notice_row(notice_id), [[marker, "1", "<p>正文</p>", "0", self.user_id, self.user_id, "0",
                                                  str(self.tenant)]])
        got = self.call("GET", "/get", query={"id": notice_id})["data"]
        self.assertCountEqual(list(got), ["id", "title", "type", "content", "status", "createTime"])
        self.assertEqual({k: v for k, v in got.items() if k != "createTime"},
                         {"id": notice_id, "title": marker, "type": 1, "content": "<p>正文</p>", "status": 0})
        self.assertIsInstance(got["createTime"], int)

        # 只写非 null 字段：content 保持，status 改为 1
        self.assertEqual(self.call("PUT", "/update", {"id": notice_id, "title": marker + "2", "type": 2, "status": 1}), ok(True))
        self.assertEqual(notice_row(notice_id)[0][:4], [marker + "2", "2", "<p>正文</p>", "1"])
        # id 为 null：跳过存在校验，不更新任何行
        self.assertEqual(self.call("PUT", "/update", {"title": "无编号", "type": 1}), ok(True))
        self.assertEqual(self.call("PUT", "/update", {"id": 999_999_999, "title": "t", "type": 1}), NOT_FOUND)

        second = self.call("POST", "/create", {"title": marker + "b", "type": 2, "content": "", "status": 1})["data"]
        page = self.call("GET", "/page", query={"pageNo": 1, "pageSize": 10, "title": marker})["data"]
        self.assertEqual((page["total"], [row["id"] for row in page["list"]]), (2, [second, notice_id]))
        page = self.call("GET", "/page", query={"pageNo": 1, "pageSize": 10, "title": marker, "status": 1, "type": 9})["data"]
        self.assertEqual(page["total"], 2)
        self.assertEqual(self.call("GET", "/page", query={"pageNo": 1, "pageSize": 201}), invalid("每页条数最大值为 200"))
        self.assertEqual(self.call("GET", "/get", query={"id": 999_999_999}), ok(None))

    def test_create_with_id_and_null_content(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
        wanted = int(run_sql("SELECT COALESCE(MAX(id), 0) + 1000 FROM system_notice;")[0][0])
        if is_postgres():  # PostgreSQL 上 @KeySequence 取序列值覆盖请求里的编号，同一编号再建照常成功
            for _ in range(2):
                created = self.call("POST", "/create", {"id": wanted, "title": "指定编号", "type": 1, "content": "c"})
                self.assertEqual(created["code"], 0, created)
                self.assertNotEqual(created["data"], wanted)
        else:
            self.assertEqual(self.call("POST", "/create", {"id": wanted, "title": "指定编号", "type": 1, "content": "c"}),
                             ok(wanted))
            self.assertEqual(self.call("POST", "/create", {"id": wanted, "title": "重复编号", "type": 1, "content": "c"}),
                             SYSTEM_ERROR)
        title = "无正文" + tag()
        self.assertEqual(self.call("POST", "/create", {"title": title, "type": 1}), SYSTEM_ERROR)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_notice WHERE tenant_id = {self.tenant} AND title = '{title}';"), 0)

    def test_delete_and_tenant_isolation(self):
        first = self.call("POST", "/create", {"title": "删除 1", "type": 1, "content": "c"})["data"]
        second = self.call("POST", "/create", {"title": "删除 2", "type": 1, "content": "c"})["data"]
        third = self.call("POST", "/create", {"title": "删除 3", "type": 1, "content": "c"})["data"]

        # 其它租户的管理员看不到、改不了、删不掉
        other = create_tenant("e2e-notice-other-" + tag())
        _, _, username, password = granted_user(other, ["system:notice:update", "system:notice:delete",
                                                        "system:notice:query"])
        other_token = login_token(other, username, password)
        self.assertEqual(self.call("GET", "/get", query={"id": first}, token=other_token, tenant=other), ok(None))
        self.assertEqual(self.call("PUT", "/update", {"id": first, "title": "越权", "type": 1}, token=other_token,
                                   tenant=other), NOT_FOUND)
        self.assertEqual(self.call("DELETE", "/delete", query={"id": first}, token=other_token, tenant=other), NOT_FOUND)
        self.assertEqual(self.call("DELETE", "/delete-list", query={"ids": f"{second},{third}"}, token=other_token,
                                   tenant=other), ok(True))
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_notice WHERE id IN ({first},{second},{third}) "
                               "AND deleted = b'0';"), 3)

        # 删除：deleteById 先校验存在；deleteByIds 不校验，不存在的编号、空成员忽略。两者都填充 updater 与 update_time
        run_sql(f"UPDATE system_notice SET updater = 'e2e-before', update_time = '2000-01-01 00:00:00' "
                f"WHERE id IN ({first},{second},{third});")
        self.assertEqual(self.call("DELETE", "/delete", query={"id": first}), ok(True))
        self.assertEqual(self.call("DELETE", "/delete", query={"id": first}), NOT_FOUND)
        self.assertEqual(self.call("DELETE", "/delete-list", query={"ids": f"{second},,{third},999999999"}), ok(True))
        self.assertEqual(self.call("DELETE", "/delete-list", query={"ids": ""}), ok(True))
        rows = run_sql("SELECT updater, deleted + 0, update_time > '2000-01-02' FROM system_notice "
                       f"WHERE id IN ({first},{second},{third}) ORDER BY id;")
        self.assertEqual(rows, [[self.user_id, "1", "1"]] * 3)

    def test_permission_matrix_update_audit_and_page(self):
        notice_id = self.call("POST", "/create", {"title": "e2e 权限 " + tag(), "type": 1, "content": "c"})["data"]
        before = notice_row(notice_id)
        notices = count(f"SELECT COUNT(*) FROM system_notice WHERE tenant_id = {self.tenant};")
        # 没有任何通知公告权限的用户：每个接口在合法参数下都是 403，数据不变
        _, _, username, password = granted_user(self.tenant, [])
        none = login_token(self.tenant, username, password)
        for method, path, body, query in (
                ("POST", "/create", {"title": "t", "type": 1, "content": "c"}, None),
                ("PUT", "/update", {"id": notice_id, "title": "越权", "type": 2}, None),
                ("DELETE", "/delete", None, {"id": notice_id}),
                ("DELETE", "/delete-list", None, {"ids": str(notice_id)}),
                ("GET", "/get", None, {"id": notice_id}),
                ("GET", "/page", None, {"pageNo": 1, "pageSize": 10})):
            with self.subTest(path=path):
                self.assertEqual(self.call(method, path, body, query=query, token=none), FORBIDDEN)
        self.assertEqual(notice_row(notice_id), before)
        # create 的 403 不能发生在写入之后：本租户（含已删除）的行数不变
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_notice WHERE tenant_id = {self.tenant};"), notices)

        # 更新填充 updater 与 update_time（updateById 的 updateFill）
        run_sql(f"UPDATE system_notice SET updater = 'e2e-before', update_time = '2000-01-01 00:00:00' WHERE id = {notice_id};")
        self.assertEqual(self.call("PUT", "/update", {"id": notice_id, "title": "改后", "type": 1}), ok(True))
        self.assertEqual(run_sql(f"SELECT updater, update_time > '2000-01-02' FROM system_notice WHERE id = {notice_id};"),
                         [[self.user_id, "1"]])

        # 标题模糊查询同 MyBatis-Plus like：值里的 _、% 不转义，按通配符匹配；其它租户查不到
        suffix = tag()
        for title in (f"e2e_n{suffix}", f"e2eXn{suffix}", f"e2e%n{suffix}"):
            self.assertEqual(self.call("POST", "/create", {"title": title, "type": 1, "content": "c"})["code"], 0)
        page = self.call("GET", "/page", query={"pageNo": 1, "pageSize": 10, "title": f"e2e_n{suffix}"})["data"]
        self.assertEqual(sorted(row["title"] for row in page["list"]), sorted([f"e2e_n{suffix}", f"e2eXn{suffix}", f"e2e%n{suffix}"]))
        page = self.call("GET", "/page", query={"pageNo": 1, "pageSize": 10, "title": f"%n{suffix}"})["data"]
        self.assertEqual(page["total"], 3)
        other = create_tenant("e2e-notice-page-" + tag())
        _, _, username, password = granted_user(other, ["system:notice:query"])
        other_token = login_token(other, username, password)
        page = self.call("GET", "/page", query={"pageNo": 1, "pageSize": 10, "title": f"n{suffix}"}, token=other_token,
                         tenant=other)["data"]
        self.assertEqual(page, {"list": [], "total": 0})

    def test_permission_and_validation_before_permission(self):
        _, _, username, password = granted_user(self.tenant, ["system:notice:query"])
        token = login_token(self.tenant, username, password)
        self.assertEqual(self.call("POST", "/create", {"title": "t", "type": 1, "content": "c"}, token=token), FORBIDDEN)
        # 请求体校验先于权限
        self.assertEqual(self.call("POST", "/create", {"type": 1}, token=token), invalid("公告标题不能为空"))
        self.assertEqual(self.call("DELETE", "/delete-list", query={"ids": "1"}, token=token), FORBIDDEN)
        self.assertEqual(self.call("GET", "/page", query={"pageNo": 1, "pageSize": 1}, token=token)["code"], 0)
        notice_id = self.call("POST", "/create", {"title": "e2e 推送权限 " + tag(), "type": 1, "content": "c"})["data"]
        self.assertEqual(self.call("POST", "/push", query={"id": notice_id}, token=token), FORBIDDEN)


@unittest.skipUnless(websocket_enabled(), "服务关闭了 WebSocket（YUDAO_WEBSOCKET_ENABLE=false）")
class NoticePushApiTest(unittest.TestCase):
    """POST /system/notice/push 经 WebSocket 推送：权限 system:notice:update，transport 缺省为 WEBSOCKET。
    推送内容的字段顺序与 SSE 推送见 test_infra_websocket、test_infra_sse。"""
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tenant = create_tenant("e2e-notice-push-" + tag())
        cls.a_id, cls.a_token, _ = new_admin(cls.tenant, "e2enp")
        cls.b_id, cls.b_token, _ = new_admin(cls.tenant, "e2enp")
        cls.other = create_tenant("e2e-notice-push-other-" + tag())
        cls.c_id, cls.c_token, _ = new_admin(cls.other, "e2enp")

    def push(self, token=None, tenant=None, **query):
        return api("POST", "/system/notice/push", token=token or self.a_token, tenant_id=tenant or self.tenant,
                   query=query)

    def create_notice(self):
        body = api("POST", "/system/notice/create", token=self.a_token, tenant_id=self.tenant,
                   body={"title": "e2e 推送 " + tag(), "type": 1, "content": "<p>正文</p>", "status": 0})
        self.assertEqual(body["code"], 0, body)
        return body["data"]

    def test_push_reaches_tenant_admins_only(self):
        notice_id = self.create_notice()
        a, b, c = connect(self.a_token), connect(self.b_token), connect(self.c_token)
        self.assertEqual(self.push(id=notice_id), ok(True))
        for client in (a, b):
            envelope = json.loads(client.recv())
            self.assertEqual(envelope["type"], "notice-push")
            content = json.loads(envelope["content"])
            self.assertEqual((content["id"], content["type"], content["content"]), (notice_id, 1, "<p>正文</p>"))
        # 另一个租户的管理员收不到
        c.recv_none()
        # 显式 WEBSOCKET 同缺省（上面没带 transport）
        self.assertEqual(self.push(id=notice_id, transport="WEBSOCKET"), ok(True))
        self.assertEqual(json.loads(a.recv())["type"], "notice-push")
        self.assertEqual(json.loads(b.recv())["type"], "notice-push")
        for client in (a, b, c):
            client.close()

    def test_push_permission(self):
        notice_id = self.create_notice()
        _, _, username, password = granted_user(self.tenant, ["system:notice:query"])
        self.assertEqual(self.push(token=login_token(self.tenant, username, password), id=notice_id), FORBIDDEN)
        # 只有 system:notice:update 权限即可推送
        _, _, username, password = granted_user(self.tenant, ["system:notice:update"])
        client = connect(self.a_token)
        self.assertEqual(self.push(token=login_token(self.tenant, username, password), id=notice_id), ok(True))
        self.assertEqual(json.loads(client.recv())["type"], "notice-push")
        client.close()

    def test_push_validation(self):
        notice_id = self.create_notice()
        bad = error(400, "推送方式必须是 WEBSOCKET 或 SSE")
        # transport 区分大小写，多个值按逗号连接后不合法
        self.assertEqual(self.push(id=notice_id, transport="websocket"), bad)
        self.assertEqual(self.push(id=notice_id, transport="sse"), bad)
        self.assertEqual(self.push(id=notice_id, transport=["WEBSOCKET", "SSE"]), bad)
        # 先查公告：不存在时按系统异常，即使推送方式不合法；另一个租户的公告按不存在处理
        self.assertEqual(self.push(id=notice_id + 1_000_000), SYSTEM_ERROR)
        self.assertEqual(self.push(id=notice_id + 1_000_000, transport="sse"), SYSTEM_ERROR)
        self.assertEqual(self.push(token=self.c_token, tenant=self.other, id=notice_id), SYSTEM_ERROR)
        self.assertEqual(self.push(), error(400, "请求参数缺失:id"))


if __name__ == "__main__":
    unittest.main()
