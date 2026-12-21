"""System 通知公告与站内信的 HTTP E2E（主实例）。"""

import time
import unittest

from e2e_support import create_tenant, request, root_admin, run_sql, sql_string
from test_auth_login import UNAUTHORIZED, bearer, tenant_headers
from apilog_fixtures import access_rows, ua_marker
from test_system_admin import FORBIDDEN, api, count, error, granted_user, invalid, login_token, ok, root_token, tag

from system_notify import (
    NoticeCases, template_body, select_hex, raw_post, raw_get,
    message_row, NotifyTemplateCases, NotifySendCases, MyNotifyMessageCases,
)


class NoticeTest(NoticeCases, unittest.TestCase):
    pass


class NotifyTemplateTest(NotifyTemplateCases, unittest.TestCase):
    pass


class NotifySendTest(NotifySendCases, unittest.TestCase):
    def test_key_order_and_number_text(self):
        """Node.js 的 JSON.parse 会把整数形式的键排到最前、丢掉 1.0 的小数点；这里按 Jackson 的 LinkedHashMap 读写。"""
        code = self.template("{b}{2}{1}{a}")
        data = ('{"userId": 900002, "userType": 2, "templateCode": "%s", "templateParams": '
                '{"b": 1.0, "2": "x", "1": 1E2, "a": -0}}') % code
        sent = raw_post("/system/notify-template/send-notify", data, self.tenant)
        self.assertEqual(sent["code"], 0, sent)
        stored = '{"b":1.0,"2":"x","1":100.0,"a":0}'
        row = message_row(sent["data"])
        self.assertEqual((row["template_content"], row["template_params"]), ("1.0x100.00", stored))
        self.assertIn('"templateParams":' + stored + ',', raw_get(f"/system/notify-message/get?id={sent['data']}",
                                                                 self.tenant))


class MyNotifyMessageTest(MyNotifyMessageCases, unittest.TestCase):
    pass


def seed_message(tenant_id, user_id, user_type=2, read=False, template_type=1, create_time=None, code="e2e_seed"):
    """直接写库造一条站内信（审计列固定为 updater 空、update_time 2000-01-01，便于断言有没有被改写），返回编号。"""
    read_time = "'2001-02-03 04:05:06'" if read else "NULL"
    created = sql_string(create_time) if create_time else "NOW()"
    return int(run_sql(
        "INSERT INTO system_notify_message (user_id, user_type, template_id, template_code, template_nickname, "
        "template_content, template_type, template_params, read_status, read_time, creator, create_time, updater, "
        f"update_time, tenant_id) VALUES ({user_id}, {user_type}, 0, {sql_string(code)}, 'e2e', 'e2e 种子', "
        f"{template_type}, '{{}}', b'{1 if read else 0}', {read_time}, '', {created}, '', '2000-01-01 00:00:00', "
        f"{tenant_id}); SELECT LAST_INSERT_ID();")[-1][0])


def message_state(ids):
    """(id, read_status, read_time, updater, update_time)，按编号升序；用来比较行有没有被改写。"""
    return run_sql("SELECT id, read_status + 0, IFNULL(read_time, 'NULL'), updater, update_time FROM "
                   f"system_notify_message WHERE id IN ({','.join(str(i) for i in ids)}) ORDER BY id;")


def list_mismatch(value):
    return error(400, "请求参数类型错误:Method parameter 'ids': Failed to convert value of type 'java.lang.String' to "
                      f"required type 'java.util.List'; For input string: \"{value}\"")


class MyNotifyMessageIsolationTest(unittest.TestCase):
    """我的站内信的隔离：别的租户（同 user_id）、同租户别的管理员、同用户的会员消息都不可见、不可标记已读。
    Java 来源：NotifyMessageMapper#selectPage(MyPage)、selectUnreadListByUserIdAndUserType、
    selectUnreadCountByUserIdAndUserType、updateListRead（NotifyMessageMapper.java:28-67，都带 user_id、user_type、
    租户条件，标记已读还带 read_status = false）；NotifyMessageController.java:57-96。"""
    maxDiff = None

    def setUp(self):
        self.tenant_a = create_tenant("e2e-notify-iso-a-" + tag())
        self.tenant_b = create_tenant("e2e-notify-iso-b-" + tag())
        self.uid, _, username, password = granted_user(self.tenant_a, [])
        self.token = login_token(self.tenant_a, username, password)
        self.other_uid = granted_user(self.tenant_a, [])[0]
        # 本人：两条未读、一条已读（编号升序）
        self.unread = [seed_message(self.tenant_a, self.uid), seed_message(self.tenant_a, self.uid)]
        self.read = seed_message(self.tenant_a, self.uid, read=True)
        # 别的租户同 user_id 的未读；同租户别的管理员的未读；同租户同 user_id 的会员消息
        self.foreign = [seed_message(self.tenant_b, self.uid), seed_message(self.tenant_b, self.uid)]
        self.others = [seed_message(self.tenant_a, self.other_uid), seed_message(self.tenant_a, self.other_uid)]
        self.member = seed_message(self.tenant_a, self.uid, user_type=1)
        self.untouchable = self.foreign + self.others + [self.member]

    def mine(self, method, path, query=None, token=None, tenant=None):
        return api(method, "/system/notify-message" + path, None, token or self.token, tenant or self.tenant_a, query)

    def page_ids(self, *pairs):
        body = self.mine("GET", "/my-page", [("pageNo", 1), ("pageSize", 10), *pairs])
        self.assertEqual(body["code"], 0, body)
        return [item["id"] for item in body["data"]["list"]]

    def test_read_status_marker(self):
        # _readStatus 是字段标记，没有 readStatus 时 Boolean 取 false（只查未读）；值不影响。AGENTS.md 第 13 节
        unread = list(reversed(self.unread))
        self.assertEqual(self.page_ids(), [self.read] + unread)
        self.assertEqual(self.page_ids(("_readStatus", "")), unread)
        self.assertEqual(self.page_ids(("_readStatus", "x")), unread)
        # Spring 6.2.19 实跑：_readStatus= 与 readStatus[]=true 同时出现时为 false（time-range-spring-probe-r9.tsv 第 10 行）
        self.assertEqual(self.page_ids(("_readStatus", ""), ("readStatus[]", "true")), unread)
        # readStatus 本身优先于标记
        self.assertEqual(self.page_ids(("readStatus", "true"), ("_readStatus", "")), [self.read])
        self.assertEqual(self.page_ids(("readStatus", "false")), unread)

    def test_tenant_isolation(self):
        # 同一个 user_id 在租户 B 有两条未读：A 的未读数、未读列表、我的分页都只含 A 的消息
        unread = list(reversed(self.unread))
        self.assertEqual(self.mine("GET", "/get-unread-count"), ok(2))
        self.assertEqual([item["id"] for item in self.mine("GET", "/get-unread-list")["data"]], unread)
        self.assertEqual([item["id"] for item in self.mine("GET", "/get-unread-list", {"size": 100})["data"]], unread)
        page = self.mine("GET", "/my-page", {"pageNo": 1, "pageSize": 10})["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (3, [self.read] + unread))
        # 反方向：租户 B 的用户（另一个 user_id）看不到租户 A 里同 user_id 的消息
        other_b, _, username, password = granted_user(self.tenant_b, [])
        token_b = login_token(self.tenant_b, username, password)
        mine_b = seed_message(self.tenant_b, other_b)
        seed_message(self.tenant_a, other_b)
        self.assertEqual(self.mine("GET", "/get-unread-count", token=token_b, tenant=self.tenant_b), ok(1))
        self.assertEqual([item["id"] for item in
                          self.mine("GET", "/get-unread-list", token=token_b, tenant=self.tenant_b)["data"]], [mine_b])

        # 标记已读改不了别的租户的消息
        before = message_state(self.untouchable)
        self.assertEqual(self.mine("PUT", "/update-read", {"ids": ",".join(str(i) for i in self.foreign)}), ok(True))
        self.assertEqual(message_state(self.untouchable), before)
        self.assertEqual(self.mine("GET", "/get-unread-count"), ok(2))
        self.assertEqual(self.mine("PUT", "/update-all-read"), ok(True))
        self.assertEqual(self.mine("GET", "/get-unread-count"), ok(0))
        self.assertEqual(message_state(self.untouchable), before)
        # 租户 B 的用户不受影响
        self.assertEqual(self.mine("GET", "/get-unread-count", token=token_b, tenant=self.tenant_b), ok(1))

    def test_other_admin_and_member_untouched(self):
        # 同租户别的管理员（user_type 2、user_id 不同）与同用户的会员消息都不算
        self.assertEqual(self.mine("GET", "/get-unread-count"), ok(2))
        self.assertNotIn(self.others[0], [item["id"] for item in self.mine("GET", "/get-unread-list")["data"]])
        self.assertEqual(self.page_ids(), [self.read] + list(reversed(self.unread)))
        before = message_state(self.untouchable)
        ids = ",".join(str(i) for i in self.others + [self.member])
        self.assertEqual(self.mine("PUT", "/update-read", {"ids": ids}), ok(True))
        self.assertEqual(message_state(self.untouchable), before)
        self.assertEqual(self.mine("GET", "/get-unread-count"), ok(2))
        self.assertEqual(self.mine("PUT", "/update-all-read"), ok(True))
        self.assertEqual(message_state(self.untouchable), before)
        # 本人的两条未读被标记
        self.assertEqual([row[1] for row in message_state(self.unread)], ["1", "1"])

    def test_read_semantics(self):
        first = self.unread[0]
        # ids 参数：缺省、非数字、只有空成员（null 成员匹配不到行）。空串见 test_unread_list_count_and_read
        before = message_state(self.unread + [self.read])
        self.assertEqual(self.mine("PUT", "/update-read"), error(400, "请求参数缺失:ids"))
        self.assertEqual(self.mine("PUT", "/update-read", {"ids": "abc"}), list_mismatch("abc"))
        self.assertEqual(self.mine("PUT", "/update-read", {"ids": f"{first},x"}), list_mismatch(f"{first},x"))
        self.assertEqual(self.mine("PUT", "/update-read", {"ids": ","}), ok(True))
        self.assertEqual(message_state(self.unread + [self.read]), before)

        # 标记已读：read_status、read_time、updater（当前用户）、update_time（updateById 之外的 update 也触发填充）
        self.assertEqual(self.mine("PUT", "/update-read", {"ids": str(first)}), ok(True))
        row = run_sql("SELECT read_status + 0, read_time IS NOT NULL, updater, update_time > '2000-01-02' "
                      f"FROM system_notify_message WHERE id = {first};")
        self.assertEqual(row, [["1", "1", self.uid, "1"]])
        # 重复标记不改写：条件含 read_status = false，行不动（read_time、updater、update_time 都保持）
        run_sql("UPDATE system_notify_message SET read_time = '2001-02-03 04:05:06', updater = 'e2e-before', "
                f"update_time = '2000-01-01 00:00:00' WHERE id = {first};")
        before = message_state([first])
        self.assertEqual(self.mine("PUT", "/update-read", {"ids": str(first)}), ok(True))
        self.assertEqual(message_state([first]), before)
        self.assertEqual(self.mine("PUT", "/update-all-read"), ok(True))
        self.assertEqual(message_state([first]), before)
        # update-all-read 标记另一条未读，同样写 updater 与 update_time；已读的那条（本来就已读）不变
        row = run_sql("SELECT read_status + 0, read_time IS NOT NULL, updater, update_time > '2000-01-02' "
                      f"FROM system_notify_message WHERE id = {self.unread[1]};")
        self.assertEqual(row, [["1", "1", self.uid, "1"]])
        self.assertEqual(message_state([self.read]), [[str(self.read), "1", "2001-02-03 04:05:06", "",
                                                       "2000-01-01 00:00:00"]])


class MyNotifyMessageAccessLogTest(unittest.TestCase):
    """get-unread-count 标注 @ApiAccessLog(enable = false)（NotifyMessageController.java:92，前端轮询），不记访问日志；
    同一用户的 get-unread-list 照常记，作为对照。"""

    def test_unread_count_not_logged(self):
        tenant = root_admin()["tenant_id"]
        _, _, username, password = granted_user(tenant, [])
        token = login_token(tenant, username, password)
        silent, logged = ua_marker(), ua_marker()
        path = "/admin-api/system/notify-message/"
        self.assertEqual(request("GET", path + "get-unread-count", headers={**bearer(token, tenant), "User-Agent": silent}),
                         ok(0))
        self.assertEqual(request("GET", path + "get-unread-list", headers={**bearer(token, tenant), "User-Agent": logged}),
                         ok([]))
        rows = access_rows(logged)
        self.assertEqual([row["request_url"] for row in rows], [path + "get-unread-list"])
        time.sleep(1.5)
        self.assertEqual(select_hex("infra_api_access_log", ["id"], f"user_agent = {sql_string(silent)}"), [])


class NotifyTemplatePermissionMatrixTest(unittest.TestCase):
    """没有任何站内信权限的用户：模板的 create、update、delete、delete-list、get、page、send-notify 在合法参数与不存在的编号下
    都是 403（@PreAuthorize 先于方法体，不会出现「站内信模版不存在」），库里的行与总数不变；两个 simple-list 只要求登录。
    Java 来源：NotifyTemplateController.java:41-102（@PreAuthorize 与 @Valid、@RequestParam 的位置）。"""
    maxDiff = None

    def setUp(self):
        self.tenant = root_admin()["tenant_id"]
        _, _, username, password = granted_user(self.tenant, [])
        self.none = login_token(self.tenant, username, password)

    def call(self, method, path, payload=None, token=None, **query):
        return api(method, "/system/notify-template" + path, payload, token or root_token(), self.tenant, query or None)

    def snapshot(self, template_id):
        return run_sql("SELECT id, name, code, type, nickname, content, params, status, IFNULL(remark, 'NULL'), updater, "
                       f"update_time, deleted + 0 FROM system_notify_template WHERE id = {template_id};")

    def test_forbidden_without_permission(self):
        code, new_code = "e2e_tpl_" + tag(), "e2e_tpl_" + tag()
        template_id = self.call("POST", "/create", template_body(code, "{a}", remark="备注"))["data"]
        before, total = self.snapshot(template_id), count("SELECT COUNT(*) FROM system_notify_template;")
        messages = f"SELECT COUNT(*) FROM system_notify_message WHERE template_code = {sql_string(code)};"
        sent_before = count(messages)
        missing, missing_code = 999_999_999, "e2e_none_" + tag()
        cases = (
            ("POST", "/create", template_body(new_code, "{a}"), {}),
            ("POST", "/create", template_body(code, "{a}"), {}),  # 编码已存在：也是 403，不是编码重复
            ("PUT", "/update", template_body(code, "改", id=template_id, name="越权"), {}),
            ("PUT", "/update", template_body(code, "改", id=missing), {}),
            ("DELETE", "/delete", None, {"id": template_id}),
            ("DELETE", "/delete", None, {"id": missing}),
            ("DELETE", "/delete-list", None, {"ids": f"{template_id},{missing}"}),
            ("DELETE", "/delete-list", None, {"ids": str(missing)}),
            ("GET", "/get", None, {"id": template_id}),
            ("GET", "/get", None, {"id": missing}),
            ("GET", "/page", None, {"pageNo": 1, "pageSize": 10}),
            ("GET", "/page", None, {"pageNo": 1, "pageSize": 10, "code": code}),
            ("POST", "/send-notify", {"userId": 1, "userType": 2, "templateCode": code, "templateParams": {"a": 1}}, {}),
            ("POST", "/send-notify", {"userId": 1, "userType": 2, "templateCode": missing_code, "templateParams": {}}, {}),
        )
        for method, path, payload, query in cases:
            with self.subTest(method=method, path=path, payload=payload, query=query):
                self.assertEqual(self.call(method, path, payload, self.none, **query), FORBIDDEN)
        self.assertEqual(self.snapshot(template_id), before)
        self.assertEqual(count("SELECT COUNT(*) FROM system_notify_template;"), total)
        self.assertEqual(count(f"SELECT COUNT(*) FROM system_notify_template WHERE code = {sql_string(new_code)};"), 0)
        self.assertEqual(count(messages), sent_before)

    def test_simple_lists_need_login_only(self):
        for path in ("/list-all-simple", "/simple-list"):
            with self.subTest(path=path):
                self.assertEqual(request("GET", "/admin-api/system/notify-template" + path,
                                         headers=tenant_headers(self.tenant)), UNAUTHORIZED)
                body = self.call("GET", path, token=self.none)
                self.assertEqual(body["code"], 0, body)


class NotifyPageParamTest(unittest.TestCase):
    """三个分页接口（模板分页、消息分页、我的分页）的 PageParam 校验（@Valid；PageParam.java:26-33）与过滤条件。"""
    maxDiff = None

    PATHS = ("/system/notify-template/page", "/system/notify-message/page", "/system/notify-message/my-page")

    def setUp(self):
        self.tenant = root_admin()["tenant_id"]

    def get(self, path, token=None, **query):
        return api("GET", path, None, token, self.tenant, query)

    def test_page_param_validation(self):
        cases = (
            ({"pageNo": 0, "pageSize": 10}, "页码最小值为 1"),
            ({"pageNo": -1, "pageSize": 10}, "页码最小值为 1"),
            ({"pageNo": 1, "pageSize": 0}, "每页条数最小值为 1"),
            ({"pageNo": 1, "pageSize": 201}, "每页条数最大值为 200"),
            ({"pageNo": "", "pageSize": 10}, "页码不能为空"),
            ({"pageNo": 1, "pageSize": ""}, "每页条数不能为空"),
        )
        for path in self.PATHS:
            for query, message in cases:
                with self.subTest(path=path, query=query):
                    self.assertEqual(self.get(path, **query), invalid(message))
            with self.subTest(path=path, query="pageSize=200"):
                self.assertEqual(self.get(path, pageNo=1, pageSize=200)["code"], 0)

    def test_message_page_filters(self):
        uid = 900_000_000 + int(tag(), 16)
        first = seed_message(self.tenant, uid, user_type=1, template_type=1, create_time="2020-01-01 00:00:00")
        second = seed_message(self.tenant, uid, user_type=2, template_type=2, create_time="2021-06-01 12:00:00")
        third = seed_message(self.tenant, uid, user_type=2, template_type=3, create_time="2022-03-03 03:03:03")

        def ids(**query):
            body = self.get("/system/notify-message/page", pageNo=1, pageSize=10, userId=uid, **query)
            self.assertEqual(body["code"], 0, body)
            return [item["id"] for item in body["data"]["list"]]

        self.assertEqual(ids(), [third, second, first])
        self.assertEqual(ids(userType=1), [first])
        self.assertEqual(ids(userType=2), [third, second])
        self.assertEqual(ids(userType=3), [])
        self.assertEqual(ids(templateType=2), [second])
        self.assertEqual(ids(userType=2, templateType=3), [third])
        # createTime 是 between 闭区间；只给一个值时 ge
        self.assertEqual(ids(createTime=["2021-06-01 12:00:00", "2022-03-03 03:03:03"]), [third, second])
        self.assertEqual(ids(createTime=["2021-01-01 00:00:00", "2021-12-31 23:59:59"]), [second])
        self.assertEqual(ids(createTime=["2022-01-01 00:00:00"]), [third])

    def test_member_and_admin_pages_with_same_user_id(self):
        """Java NotifyMessageController 的 my-page 固定为 ADMIN，管理端 page 按 userType 筛选。"""
        uid, _, username, password = granted_user(self.tenant, [])
        token = login_token(self.tenant, username, password)
        member = seed_message(self.tenant, uid, user_type=1)
        admin = seed_message(self.tenant, uid, user_type=2)
        # 同一个数字 ID 可同时属于会员与管理员。切换查询时不应串读，也不能依赖先执行哪种查询。
        for user_type, expected in ((1, member), (2, admin), (1, member)):
            managed = self.get("/system/notify-message/page", userId=uid, userType=user_type,
                               pageNo=1, pageSize=10)
            mine = self.get("/system/notify-message/my-page", token, pageNo=1, pageSize=10)
            for body, message_id in ((managed, expected), (mine, admin)):
                self.assertEqual(body["code"], 0, body)
                self.assertEqual([item["id"] for item in body["data"]["list"]], [message_id])

    def test_my_page_filters(self):
        tenant = self.tenant
        uid, _, username, password = granted_user(tenant, [])
        token = login_token(tenant, username, password)
        first = seed_message(tenant, uid, create_time="2020-01-01 00:00:00")
        second = seed_message(tenant, uid, read=True, create_time="2021-06-01 12:00:00")
        third = seed_message(tenant, uid, create_time="2022-03-03 03:03:03")

        def ids(**query):
            body = self.get("/system/notify-message/my-page", token, pageNo=1, pageSize=10, **query)
            self.assertEqual(body["code"], 0, body)
            return [item["id"] for item in body["data"]["list"]]

        self.assertEqual(ids(createTime=["2021-01-01 00:00:00", "2021-12-31 23:59:59"]), [second])
        self.assertEqual(ids(createTime=["2021-06-01 12:00:00", "2022-03-03 03:03:03"], readStatus="false"), [third])
        self.assertEqual(ids(createTime=["2022-01-01 00:00:00"]), [third])
        self.assertEqual(ids(readStatus="true"), [second])
        self.assertEqual(ids(readStatus="false"), [third, first])
        # readStatus 不是布尔值：查询对象绑定失败（400）。ConversionService 失败后回退 CustomBooleanEditor，回显原值
        # （Spring 6.2.19 实跑：nodejs/src/framework/web/testdata/time-range-spring-probe-r9.tsv）
        body = self.get("/system/notify-message/my-page", token, pageNo=1, pageSize=10, readStatus=" abc ")
        self.assertEqual(body, {"code": 400, "data": None, "msg": (
            "请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type "
            "'java.lang.Boolean' for property 'readStatus'; Invalid boolean value [ abc ]")})


if __name__ == "__main__":
    unittest.main()
