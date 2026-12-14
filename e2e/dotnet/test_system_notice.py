"""（自 e2e/go/test_system_notify.py 的 NoticeTest 移植，断言不变；站内信见 test_system_notify.py。）

System 通知公告的 HTTP E2E（主实例）：公告的增删改查、删除人回填、校验与显式 id、两租户隔离与权限。推送见
test_infra_websocket.py、test_infra_sse.py。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- NoticeController、NoticeServiceImpl（创建照写请求里的字段，status 为 null 取列默认值 0，content 为 null 违反 NOT NULL；
  更新 id 为 null 时跳过存在校验且不更新；批量删除不校验）、NoticeMapper#selectPage
- 删除按 MyBatis-Plus 3.5.18.1 的 deleteById、deleteByIds 写删除人与更新时间（DefaultDBFieldHandler）
"""

import unittest

from e2e_support import create_tenant, is_postgres, root_admin, run_sql
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, api, error, granted_user, invalid, login_token, ok, tag

NOTICE_NOT_FOUND = error(1_002_008_001, "当前通知公告不存在")


def assert_delete_fills_updater(test, table, permission, create, path_call):
    """A 创建、B 单删与批删：deleteById、deleteByIds 按 DefaultDBFieldHandler 写删除人与更新时间，创建人保留
    （MyBatis-Plus 3.5.18.1 BoundSql：SET updater=?, update_time=?, deleted=1）。"""
    tenant = root_admin()["tenant_id"]
    user_id, _, username, password = granted_user(tenant, [permission])
    token = login_token(tenant, username, password)
    single, batch = create(), create()
    run_sql(f"UPDATE {table} SET update_time = '2000-01-01 00:00:00' WHERE id IN ({single}, {batch});")
    test.assertEqual(path_call("DELETE", "/delete", token=token, id=single), ok(True))
    test.assertEqual(path_call("DELETE", "/delete-list", token=token, ids=f"{batch}"), ok(True))
    rows = run_sql(f"SELECT creator, updater, deleted + 0, update_time > '2000-01-02' FROM {table} "
                   f"WHERE id IN ({single}, {batch}) ORDER BY id;")
    root = str(root_admin()["user_id"])
    test.assertEqual(rows, [[root, str(user_id), "1", "1"], [root, str(user_id), "1", "1"]])


class NoticeTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tenant = root_admin()["tenant_id"]

    def call(self, method, path, payload=None, tenant=None, token=None, **query):
        return api(method, "/system/notice" + path, payload, token, tenant or self.tenant, query or None)

    def test_crud(self):
        title = "e2e 公告 " + tag()
        created = self.call("POST", "/create", {"title": title, "type": 1, "content": "<p>内容</p>"})
        self.assertEqual(created["code"], 0, created)
        notice_id = created["data"]
        got = self.call("GET", "/get", id=notice_id)["data"]
        self.assertEqual({k: v for k, v in got.items() if k != "createTime"},
                         {"id": notice_id, "title": title, "type": 1, "content": "<p>内容</p>", "status": 0})
        self.assertIsInstance(got["createTime"], int)
        self.assertEqual(self.call("GET", "/get", id=999_999_999), ok(None))

        # content、status 为 null 时不写
        self.assertEqual(self.call("PUT", "/update", {"id": notice_id, "title": title + "改", "type": 2}), ok(True))
        got = self.call("GET", "/get", id=notice_id)["data"]
        self.assertEqual((got["title"], got["type"], got["content"], got["status"]), (title + "改", 2, "<p>内容</p>", 0))
        self.assertEqual(self.call("PUT", "/update", {"id": notice_id, "title": title, "type": 1, "content": "",
                                                      "status": 1}), ok(True))
        got = self.call("GET", "/get", id=notice_id)["data"]
        self.assertEqual((got["content"], got["status"]), ("", 1))
        # id 为 null：跳过存在校验，也不更新任何行
        self.assertEqual(self.call("PUT", "/update", {"title": "不会写入", "type": 1}), ok(True))
        self.assertEqual(self.call("PUT", "/update", {"id": 999_999_999, "title": "x", "type": 1}), NOTICE_NOT_FOUND)

        other = self.call("POST", "/create", {"title": title + " 2", "type": 1, "content": "c", "status": 0})["data"]
        page = self.call("GET", "/page", pageNo=1, pageSize=10, title=title)["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (2, [other, notice_id]))
        page = self.call("GET", "/page", pageNo=1, pageSize=10, title=title, status=1)["data"]
        self.assertEqual([item["id"] for item in page["list"]], [notice_id])

        self.assertEqual(self.call("DELETE", "/delete", id=notice_id), ok(True))
        self.assertEqual(self.call("GET", "/get", id=notice_id), ok(None))
        self.assertEqual(self.call("DELETE", "/delete", id=notice_id), NOTICE_NOT_FOUND)
        # 批量删除不校验存在；null 成员与空集合都不报错
        self.assertEqual(self.call("DELETE", "/delete-list", ids=f"{other},,999999999"), ok(True))
        self.assertEqual(self.call("GET", "/get", id=other), ok(None))
        self.assertEqual(self.call("DELETE", "/delete-list", ids=""), ok(True))

    def test_delete_fills_updater(self):
        assert_delete_fills_updater(self, "system_notice", "system:notice:delete", lambda: self.call(
            "POST", "/create", {"title": "e2e 删除人 " + tag(), "type": 1, "content": "c"})["data"], self.call)

    def test_validation_and_explicit_id(self):
        cases = (
            ({"type": 1, "content": "c"}, invalid("公告标题不能为空")),
            ({"title": "  ", "type": 1, "content": "c"}, invalid("公告标题不能为空")),
            ({"title": "x" * 51, "type": 1, "content": "c"}, invalid("公告标题不能超过50个字符")),
            # @Size 按 UTF-16 计数：26 个 emoji 是 52
            ({"title": "😀" * 26, "type": 1, "content": "c"}, invalid("公告标题不能超过50个字符")),
            ({"title": "t", "content": "c"}, invalid("公告类型不能为空")),
        )
        for payload, expected in cases:
            self.assertEqual(self.call("POST", "/create", payload), expected, payload)
        self.assertEqual(self.call("POST", "/create", {"title": "😀" * 25, "type": 1, "content": "c"})["code"], 0)
        # content 为 null：插入时不写该列，违反 NOT NULL
        self.assertEqual(self.call("POST", "/create", {"title": "t", "type": 1}), SYSTEM_ERROR)

        explicit = int(run_sql("SELECT COALESCE(MAX(id), 0) FROM system_notice;")[-1][0]) + 1000 + int(tag(), 16) % 1000
        if is_postgres():  # PostgreSQL 上 @KeySequence 取序列值覆盖请求里的编号，同一编号再建照常成功
            for _ in range(2):
                created = self.call("POST", "/create", {"id": explicit, "title": "t", "type": 1, "content": "c"})
                self.assertEqual(created["code"], 0, created)
                self.assertNotEqual(created["data"], explicit)
            return
        self.assertEqual(self.call("POST", "/create", {"id": explicit, "title": "t", "type": 1, "content": "c"}),
                         ok(explicit))
        self.assertEqual(self.call("POST", "/create", {"id": explicit, "title": "t", "type": 1, "content": "c"}),
                         SYSTEM_ERROR)

    def test_tenant_isolation_and_permission(self):
        tenant_b = create_tenant("e2e-notice-b-" + tag())
        notice_id = self.call("POST", "/create", {"title": "e2e 隔离", "type": 1, "content": "c"})["data"]
        _, _, username, password = granted_user(tenant_b, ["system:notice:query", "system:notice:delete"])
        token = login_token(tenant_b, username, password)
        self.assertEqual(self.call("GET", "/get", tenant=tenant_b, token=token, id=notice_id), ok(None))
        self.assertEqual(self.call("DELETE", "/delete", tenant=tenant_b, token=token, id=notice_id), NOTICE_NOT_FOUND)
        self.assertEqual(self.call("GET", "/page", tenant=tenant_b, token=token, pageNo=1, pageSize=10,
                                   title="e2e 隔离")["data"], {"list": [], "total": 0})
        self.assertEqual(self.call("GET", "/get", id=notice_id)["data"]["id"], notice_id)
        # 没有 system:notice:create：参数校验先于权限
        self.assertEqual(self.call("POST", "/create", {"type": 1}, tenant=tenant_b, token=token),
                         invalid("公告标题不能为空"))
        self.assertEqual(self.call("POST", "/create", {"title": "t", "type": 1, "content": "c"}, tenant=tenant_b,
                                   token=token), FORBIDDEN)
        rows = run_sql(f"SELECT tenant_id FROM system_notice WHERE id = {notice_id};")
        self.assertEqual(rows, [[str(self.tenant)]])


if __name__ == "__main__":
    unittest.main()
