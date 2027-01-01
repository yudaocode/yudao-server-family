"""System 通知公告与站内信的 HTTP E2E（主实例）：公告的增删改查与两租户隔离，站内信模板的增删改查、参数名解析与编码唯一，
发送时模板参数的顺序、类型与格式化，「我的站内信」的未读列表、计数与标记已读。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- NoticeController、NoticeServiceImpl（创建照写请求里的字段，status 为 null 取列默认值 0，content 为 null 违反 NOT NULL；
  更新 id 为 null 时跳过存在校验且不更新；批量删除不校验）、NoticeMapper#selectPage；推送随 WebSocket、SSE 阶段实现，不在这里
- NotifyTemplateServiceImpl（参数名按预编译的 `\\{(.*?)}` 不带 DOTALL 解析；更新时 id 为 null 报模板不存在；编码唯一）、
  NotifySendServiceImpl（模板关闭时返回 null；参数逐个校验不为 null；StrUtil.format 按 Map 顺序依次替换）、
  NotifyMessageServiceImpl、NotifyMessageMapper（标记已读只改当前用户未读的；未读列表 selectListLimitN）
- NotifyTemplateDO 标注 @TenantIgnore；NotifyMessageDO 按租户隔离；template_params 是 varchar(255) NOT NULL
- 模板参数的读取、toString 与写回 JSON 来自 Jackson 2.21.4、hutool 5.8.48 实跑（output/go/notify-probe）
"""

from e2e_support import create_tenant, is_postgres, is_sqlserver, request, root_admin, run_sql, sql_string
from apilog_fixtures import select_hex
from test_auth_login import bearer
from test_system_admin import (FORBIDDEN, SYSTEM_ERROR, api, error, granted_user, invalid, login_token, ok, root_token,
                               tag)

NOTICE_NOT_FOUND = error(1_002_008_001, "当前通知公告不存在")
TEMPLATE_NOT_EXISTS = error(1_002_026_000, "站内信模版不存在")


def code_duplicate(code):
    return error(1_002_026_001, f"已经存在编码为【{code}】的站内信模板")


def param_miss(key):
    return error(1_002_028_000, f"模板参数({key})缺失")


def template_body(code, content, status=0, **overrides):
    return {"name": "e2e 模板", "code": code, "type": 1, "nickname": "e2e 发送人", "content": content,
            "status": status, **overrides}


def raw_post(path, data, tenant_id, token=None):
    """原样发送 JSON 文本（用来带重复的键、保留数字写法）。"""
    headers = {**bearer(token or root_token(), tenant_id), "Content-Type": "application/json"}
    return request("POST", "/admin-api" + path, headers=headers, data=data.encode("utf-8"))


def raw_get(path, tenant_id, token=None):
    """响应原文，用来比较 JSON 的写法（键的顺序、数字与字符串）。"""
    _, _, payload = request("GET", "/admin-api" + path, headers=bearer(token or root_token(), tenant_id), raw=True)
    return payload.decode("utf-8")


def message_row(message_id):
    return select_hex("system_notify_message",
                      ["user_id", "user_type", "template_code", "template_nickname", "template_content",
                       "template_type", "template_params", "read_status + 0", "read_time IS NULL", "tenant_id"],
                      f"id = {message_id}")[0]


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


class NoticeCases:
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
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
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


class NotifyTemplateCases:
    maxDiff = None

    def setUp(self):
        self.tenant = root_admin()["tenant_id"]

    def call(self, method, path, payload=None, tenant=None, token=None, **query):
        return api(method, "/system/notify-template" + path, payload, token, tenant or self.tenant, query or None)

    def test_crud_and_params(self):
        code = "e2e_tpl_" + tag()
        content = "你好 {name}，{a\nb} {a\tb} {name} {} {{x}"
        created = self.call("POST", "/create", template_body(code, content, remark="备注"))
        self.assertEqual(created["code"], 0, created)
        template_id = created["data"]
        got = self.call("GET", "/get", id=template_id)["data"]
        # 换行不在参数名里（Pattern 不带 DOTALL），制表符在；重复的参数名保留
        self.assertEqual({k: v for k, v in got.items() if k != "createTime"}, {
            "id": template_id, "name": "e2e 模板", "code": code, "type": 1, "nickname": "e2e 发送人",
            "content": content, "params": ["name", "a\tb", "name", "", "{x"], "status": 0, "remark": "备注"})
        self.assertEqual(select_hex("system_notify_template", ["params"], f"id = {template_id}"),
                         [{"params": '["name","a\\tb","name","","{x"]'}])
        self.assertEqual(self.call("GET", "/get", id=999_999_999), ok(None))

        # remark 为 null 不写；参数名随内容重算
        self.assertEqual(self.call("PUT", "/update", template_body(code, "无参数", id=template_id, status=1, type=3)),
                         ok(True))
        got = self.call("GET", "/get", id=template_id)["data"]
        self.assertEqual((got["content"], got["params"], got["status"], got["type"], got["remark"]),
                         ("无参数", [], 1, 3, "备注"))
        self.assertEqual(self.call("PUT", "/update", template_body(code, "x")), TEMPLATE_NOT_EXISTS)
        self.assertEqual(self.call("PUT", "/update", template_body(code, "x", id=999_999_999)), TEMPLATE_NOT_EXISTS)

        page = self.call("GET", "/page", pageNo=1, pageSize=10, code=code[4:], status=1)["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (1, [template_id]))
        self.assertEqual(self.call("GET", "/page", pageNo=1, pageSize=10, code=code, status=0)["data"],
                         {"list": [], "total": 0})

        self.assertEqual(self.call("DELETE", "/delete", id=template_id), ok(True))
        self.assertEqual(self.call("GET", "/get", id=template_id), ok(None))
        self.assertEqual(self.call("DELETE", "/delete", id=template_id), TEMPLATE_NOT_EXISTS)
        self.assertEqual(self.call("DELETE", "/delete-list", ids=""), ok(True))

    def test_delete_fills_updater(self):
        assert_delete_fills_updater(self, "system_notify_template", "system:notify-template:delete", lambda: self.call(
            "POST", "/create", template_body("e2e_tpl_" + tag(), "c"))["data"], self.call)

    def test_code_unique_and_simple_list(self):
        code, other = "e2e_tpl_" + tag(), "e2e_tpl_" + tag()
        first = self.call("POST", "/create", template_body(code, "{a}"))["data"]
        second = self.call("POST", "/create", template_body(other, "{a}", status=1))["data"]
        self.assertEqual(self.call("POST", "/create", template_body(code, "x")), code_duplicate(code))
        self.assertEqual(self.call("PUT", "/update", template_body(code, "x", id=second)), code_duplicate(code))
        self.assertEqual(self.call("PUT", "/update", template_body(code, "x", id=first, name="自己")), ok(True))
        for path in ("/list-all-simple", "/simple-list"):
            listed = self.call("GET", path)["data"]
            self.assertIn({"id": first, "name": "自己", "code": code}, listed)
            self.assertNotIn(second, [item["id"] for item in listed])
        self.assertEqual(self.call("DELETE", "/delete-list", ids=f"{first},,{second}"), ok(True))
        self.assertEqual(self.call("GET", "/get", id=second), ok(None))
        # 删除后编码可以再用
        self.assertEqual(self.call("POST", "/create", template_body(code, "x"))["code"], 0)

    def test_validation_and_limits(self):
        if is_sqlserver():
            self.skipTest("SQL Server 自增主键拒绝请求里的显式 id（Java 同契约）")
        code = "e2e_tpl_" + tag()
        cases = (
            (template_body(code, "c", name=""), invalid("模版名称不能为空")),
            ({**template_body(code, "c"), "code": None}, invalid("模版编码不能为空")),
            (template_body(code, "c", type=None), invalid("模版类型不能为空")),
            (template_body(code, "c", nickname=""), invalid("发送人名称不能为空")),
            (template_body(code, ""), invalid("模版内容不能为空")),
            (template_body(code, "c", status=None), invalid("状态不能为空")),
            (template_body(code, "c", status=2), invalid("状态必须是 [0, 1]")),
        )
        for payload, expected in cases:
            self.assertEqual(self.call("POST", "/create", payload), expected, payload)
        # 编码只校验 @NotNull，空串照写
        empty_code = self.call("POST", "/create", template_body("", "c"))
        self.assertEqual(empty_code["code"], 0, empty_code)
        self.assertEqual(self.call("DELETE", "/delete", id=empty_code["data"]), ok(True))
        # params 列 varchar(255)：参数名的 JSON 超长时写库失败
        many = "".join("{p%02d}" % i for i in range(60))
        self.assertEqual(self.call("POST", "/create", template_body(code, many)), SYSTEM_ERROR)

        explicit = int(run_sql("SELECT COALESCE(MAX(id), 0) FROM system_notify_template;")[-1][0]) + 1000 + \
            int(tag(), 16) % 1000
        if is_postgres():  # PostgreSQL 上 @KeySequence 取序列值覆盖请求里的编号，同一编号再建照常成功
            for template_code in (code, "e2e_tpl_" + tag()):
                created = self.call("POST", "/create", template_body(template_code, "c", id=explicit))
                self.assertEqual(created["code"], 0, created)
                self.assertNotEqual(created["data"], explicit)
            return
        self.assertEqual(self.call("POST", "/create", template_body(code, "c", id=explicit)), ok(explicit))
        self.assertEqual(self.call("POST", "/create", template_body("e2e_tpl_" + tag(), "c", id=explicit)),
                         SYSTEM_ERROR)

    def test_tenant_ignore_and_permission(self):
        tenant_b = create_tenant("e2e-notify-b-" + tag())
        code = "e2e_tpl_" + tag()
        template_id = self.call("POST", "/create", template_body(code, "{a}"))["data"]
        _, _, username, password = granted_user(tenant_b, ["system:notify-template:query"])
        token = login_token(tenant_b, username, password)
        # 模板不分租户
        self.assertEqual(self.call("GET", "/get", tenant=tenant_b, token=token, id=template_id)["data"]["code"], code)
        self.assertEqual(self.call("POST", "/create", template_body(code, ""), tenant=tenant_b, token=token),
                         invalid("模版内容不能为空"))
        self.assertEqual(self.call("POST", "/create", template_body(code, "x"), tenant=tenant_b, token=token),
                         FORBIDDEN)
        self.assertEqual(self.call("POST", "/send-notify", {"userId": 1, "userType": 2, "templateCode": code},
                                   tenant=tenant_b, token=token), FORBIDDEN)


class NotifySendCases:
    maxDiff = None

    def setUp(self):
        self.tenant = root_admin()["tenant_id"]

    def send(self, payload, tenant=None):
        return api("POST", "/system/notify-template/send-notify", payload, tenant_id=tenant or self.tenant)

    def template(self, content, status=0):
        code = "e2e_send_" + tag()
        created = api("POST", "/system/notify-template/create", template_body(code, content, status=status, type=7),
                      tenant_id=self.tenant)
        self.assertEqual(created["code"], 0, created)
        return code

    def test_params_order_types_and_format(self):
        code = self.template("你好 {name}，订单 {id} 金额 {amount} 详情 {detail}")
        # 重复的键：位置不变、取最后的值；超出 JS 安全整数的 Long 写成字符串；Double 按 Java Double#toString
        data = ('{"userId": 900001, "userType": 2, "templateCode": "%s", "templateParams": {"name": "张三", '
                '"id": 9007199254740993, "amount": 1.50, "detail": {"b": [1, "x", null], "a": 1e2}, "name": "李四", '
                '"extra": "{id}"}}') % code
        sent = raw_post("/system/notify-template/send-notify", data, self.tenant)
        self.assertEqual(sent["code"], 0, sent)
        message_id = sent["data"]
        stored = ('{"name":"李四","id":"9007199254740993","amount":1.5,"detail":{"b":[1,"x",null],"a":100.0},'
                  '"extra":"{id}"}')
        self.assertEqual(message_row(message_id), {
            "user_id": "900001", "user_type": "2", "template_code": code, "template_nickname": "e2e 发送人",
            "template_content": "你好 李四，订单 9007199254740993 金额 1.5 详情 {b=[1, x, null], a=100.0}",
            "template_type": "7", "template_params": stored, "read_status + 0": "0", "read_time IS NULL": "1",
            "tenant_id": str(self.tenant)})
        self.assertIn('"templateParams":' + stored + ',', raw_get(f"/system/notify-message/get?id={message_id}",
                                                                 self.tenant))

        # 依次替换：先替换进去的 {a} 会被后面的键替换
        code = self.template("{a}{b}")
        message_id = self.send({"userId": 900001, "userType": 1, "templateCode": code,
                                "templateParams": {"b": "{a}", "a": "X"}})["data"]
        row = message_row(message_id)
        self.assertEqual((row["template_content"], row["user_type"]), ("XX", "1"))
        # userType 只有 1 按会员，其它按管理员
        message_id = self.send({"userId": 900001, "userType": 3, "templateCode": code,
                                "templateParams": {"a": 1, "b": True}})["data"]
        row = message_row(message_id)
        self.assertEqual((row["template_content"], row["user_type"]), ("1true", "2"))

    def test_missing_params_and_nulls(self):
        code = self.template("{a}{b}")
        self.assertEqual(self.send({"userId": 1, "userType": 2, "templateCode": code, "templateParams": {"a": 1}}),
                         param_miss("b"))
        self.assertEqual(self.send({"userId": 1, "userType": 2, "templateCode": code,
                                    "templateParams": {"b": 1, "a": None}}), param_miss("a"))
        # templateParams 为 null：模板有参数时空指针，没有参数时写库违反 template_params 的 NOT NULL
        self.assertEqual(self.send({"userId": 1, "userType": 2, "templateCode": code}), SYSTEM_ERROR)
        plain = self.template("没有参数")
        self.assertEqual(self.send({"userId": 1, "userType": 2, "templateCode": plain}), SYSTEM_ERROR)
        message_id = self.send({"userId": 1, "userType": 2, "templateCode": plain, "templateParams": {}})["data"]
        self.assertEqual(message_row(message_id)["template_params"], "{}")
        # template_params 是 varchar(255)，超长时写库失败
        self.assertEqual(self.send({"userId": 1, "userType": 2, "templateCode": plain,
                                    "templateParams": {"long": "x" * 300}}), SYSTEM_ERROR)

    def legacy_template(self, content, params):
        """经 SQL 写入历史或导入格式的模板（params 列不是接口会写出的字符串数组）。"""
        code = "e2e_legacy_" + tag()
        template_id = int(run_sql(
            "INSERT INTO system_notify_template (name, code, type, nickname, content, params, status) VALUES "
            f"('e2e 旧模板', {sql_string(code)}, 1, 'e2e', {sql_string(content)}, {sql_string(params)}, 0); "
            "SELECT LAST_INSERT_ID();")[-1][0])
        # 畸形历史参数不能留给后续读取全部启用模板的用例。
        self.addCleanup(run_sql, f"DELETE FROM system_notify_template WHERE id = {template_id};")
        return code, template_id

    def test_legacy_params_column(self):
        # params 列按 Jackson List<String> 读取：数字取原文、布尔转文本、null 保留；发送时 null 参数名按 Map#get(null)
        # 报「模板参数(null)缺失」；成员是对象时读取失败；空白（Character.isWhitespace，含 U+001C）读成 null
        get = lambda template_id: api("GET", "/system/notify-template/get", tenant_id=self.tenant, query={"id": template_id})
        code, template_id = self.legacy_template("{1}{true}", "[1,true,null]")
        self.assertEqual(get(template_id)["data"]["params"], ["1", "true", None])
        self.assertEqual(self.send({"userId": 1, "userType": 2, "templateCode": code,
                                    "templateParams": {"1": "a", "true": "b"}}), param_miss("null"))
        code, _ = self.legacy_template("{1.0}{false}", "[1.0,false]")
        sent = self.send({"userId": 1, "userType": 2, "templateCode": code, "templateParams": {"1.0": "a", "false": "b"}})
        self.assertEqual(sent["code"], 0, sent)
        self.assertEqual(message_row(sent["data"])["template_content"], "ab")
        # 只读第一个根数组，其后的文本与第二个根值忽略（JsonUtils 的 ObjectMapper 不开 FAIL_ON_TRAILING_TOKENS）
        code, template_id = self.legacy_template("{a}", '[7, "a"] ignored ["b"]')
        self.assertEqual(get(template_id)["data"]["params"], ["7", "a"])
        sent = self.send({"userId": 1, "userType": 2, "templateCode": code, "templateParams": {"7": "x", "a": "y"}})
        self.assertEqual(sent["code"], 0, sent)
        self.assertEqual(message_row(sent["data"])["template_content"], "y")
        code, template_id = self.legacy_template("x", "[{}]")
        self.assertEqual(get(template_id), SYSTEM_ERROR)
        self.assertEqual(self.send({"userId": 1, "userType": 2, "templateCode": code, "templateParams": {}}), SYSTEM_ERROR)
        code, template_id = self.legacy_template("x", " \u001c")
        self.assertEqual(get(template_id)["data"]["params"], None)
        # params 为 null：validateTemplateParams 遍历时空指针
        self.assertEqual(self.send({"userId": 1, "userType": 2, "templateCode": code, "templateParams": {}}), SYSTEM_ERROR)

    def test_template_state_and_validation(self):
        disabled = self.template("{a}", status=1)
        before = run_sql(f"SELECT COUNT(*) FROM system_notify_message WHERE template_code = {sql_string(disabled)};")
        self.assertEqual(self.send({"userId": 1, "userType": 2, "templateCode": disabled}), ok(None))
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_notify_message WHERE template_code = "
                                 f"{sql_string(disabled)};"), before)
        self.assertEqual(self.send({"userId": 1, "userType": 2, "templateCode": "e2e_none_" + tag()}),
                         TEMPLATE_NOT_EXISTS)
        cases = (
            ({"userType": 2, "templateCode": "x"}, invalid("用户id不能为空")),
            ({"userId": 1, "templateCode": "x"}, invalid("用户类型不能为空")),
            ({"userId": 1, "userType": 2, "templateCode": ""}, invalid("模板编码不能为空")),
            ({"userId": 1, "userType": 2, "templateCode": "x", "templateParams": ""}, error(400, "请求参数类型错误:")),
            ({"userId": 1, "userType": 2, "templateCode": "x", "templateParams": " "}, error(400, "请求参数类型错误:")),
            ({"userId": 1, "userType": 2, "templateCode": "x", "templateParams": "a"},
             error(400, "请求参数类型错误:templateParams")),
            ({"userId": 1, "userType": 2, "templateCode": "x", "templateParams": [1]},
             error(400, "请求参数类型错误:templateParams")),
        )
        for payload, expected in cases:
            self.assertEqual(self.send(payload), expected, payload)


class MyNotifyMessageCases:
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tenant = root_admin()["tenant_id"]
        cls.user_id, _, username, password = granted_user(cls.tenant, [])
        cls.token = login_token(cls.tenant, username, password)
        code = "e2e_my_" + tag()
        api("POST", "/system/notify-template/create", template_body(code, "第 {n} 条"), tenant_id=cls.tenant)
        cls.ids = []
        for n in range(3):
            sent = api("POST", "/system/notify-template/send-notify",
                       {"userId": int(cls.user_id), "userType": 2, "templateCode": code, "templateParams": {"n": n}},
                       tenant_id=cls.tenant)
            assert sent["code"] == 0, sent
            cls.ids.append(sent["data"])
        # 同一编号的会员消息、别的用户的消息都不算
        cls.member = api("POST", "/system/notify-template/send-notify",
                         {"userId": int(cls.user_id), "userType": 1, "templateCode": code, "templateParams": {"n": 9}},
                         tenant_id=cls.tenant)["data"]
        cls.code = code

    def mine(self, method, path, **query):
        return api(method, "/system/notify-message" + path, None, self.token, self.tenant, query or None)

    def test_unread_list_count_and_read(self):
        self.assertEqual(self.mine("GET", "/get-unread-count"), ok(3))
        listed = self.mine("GET", "/get-unread-list")["data"]
        self.assertEqual([item["id"] for item in listed], list(reversed(self.ids)))
        self.assertEqual(listed[0]["templateContent"], "第 2 条")
        self.assertEqual(listed[0]["templateParams"], {"n": 2})
        self.assertEqual(listed[0]["readTime"], None)
        self.assertEqual([item["id"] for item in self.mine("GET", "/get-unread-list", size=2)["data"]],
                         [self.ids[2], self.ids[1]])
        self.assertEqual(self.mine("GET", "/get-unread-list", size=0), ok([]))
        # defaultValue="10"（Spring 6.2.19 实跑）：空串、只有空白、重复参数首项是字面空串都取 10；首项有效时忽略其余
        for size in ("", " ", "\t", ["", "abc"]):
            with self.subTest(size=size):
                self.assertEqual(len(self.mine("GET", "/get-unread-list", size=size)["data"]), 3)
        self.assertEqual(len(self.mine("GET", "/get-unread-list", size=["2", "abc"])["data"]), 2)
        # 负数：selectListLimitN 抛 IllegalArgumentException
        self.assertEqual(self.mine("GET", "/get-unread-list", size=-1), SYSTEM_ERROR)
        mismatch = ("请求参数类型错误:Method parameter 'size': Failed to convert value of type '{}' to "
                    "required type 'java.lang.Integer'; For input string: \"{}\"")
        self.assertEqual(self.mine("GET", "/get-unread-list", size="abc"), error(400, mismatch.format("java.lang.String", "abc")))
        # 重复参数首项只有空白：回退到逗号拼接后的整串转换
        self.assertEqual(self.mine("GET", "/get-unread-list", size=[" ", "5"]),
                         error(400, mismatch.format("java.lang.String[]", ",5")))
        self.assertEqual(self.mine("GET", "/get-unread-list", size=["\t", " "]),
                         error(400, mismatch.format("java.lang.String[]", ",")))

        # 标记已读：只改自己的、未读的；别人的编号与 null 成员匹配不到行；空集合生成 IN () 报错
        self.assertEqual(self.mine("PUT", "/update-read", ids=f"{self.ids[0]},,{self.member}"), ok(True))
        self.assertEqual(self.mine("GET", "/get-unread-count"), ok(2))
        self.assertEqual(self.mine("PUT", "/update-read", ids=""), SYSTEM_ERROR)
        read = self.mine("GET", "/my-page", pageNo=1, pageSize=10, readStatus="true")["data"]
        self.assertEqual([item["id"] for item in read["list"]], [self.ids[0]])
        self.assertTrue(read["list"][0]["readStatus"])
        self.assertIsInstance(read["list"][0]["readTime"], int)
        unread = self.mine("GET", "/my-page", pageNo=1, pageSize=10, readStatus="false")["data"]
        self.assertEqual([item["id"] for item in unread["list"]], [self.ids[2], self.ids[1]])
        self.assertEqual(self.mine("GET", "/my-page", pageNo=1, pageSize=10)["data"]["total"], 3)
        self.assertEqual(message_row(self.member)["read_status + 0"], "0")

        self.assertEqual(self.mine("PUT", "/update-all-read"), ok(True))
        self.assertEqual(self.mine("GET", "/get-unread-count"), ok(0))
        self.assertEqual(self.mine("GET", "/get-unread-list"), ok([]))
        self.assertEqual(message_row(self.member)["read_status + 0"], "0")

    def test_admin_page_and_tenant(self):
        # 管理端查询要 system:notify-message:query
        self.assertEqual(self.mine("GET", "/get", id=self.ids[0]), FORBIDDEN)
        self.assertEqual(self.mine("GET", "/page", pageNo=1, pageSize=10), FORBIDDEN)
        page = api("GET", "/system/notify-message/page", tenant_id=self.tenant, query={
            "pageNo": 1, "pageSize": 10, "userId": self.user_id, "templateCode": self.code[3:], "userType": 1})["data"]
        self.assertEqual((page["total"], [item["id"] for item in page["list"]]), (1, [self.member]))
        got = api("GET", "/system/notify-message/get", tenant_id=self.tenant, query={"id": self.member})["data"]
        self.assertEqual({k: v for k, v in got.items() if k not in ("createTime", "readTime", "readStatus")}, {
            "id": self.member, "userId": int(self.user_id), "userType": 1, "templateId": got["templateId"],
            "templateCode": self.code, "templateNickname": "e2e 发送人", "templateContent": "第 9 条",
            "templateType": 1, "templateParams": {"n": 9}})
        # 站内信按租户隔离
        tenant_b = create_tenant("e2e-notify-msg-b-" + tag())
        _, _, username, password = granted_user(tenant_b, ["system:notify-message:query"])
        token = login_token(tenant_b, username, password)
        self.assertEqual(api("GET", "/system/notify-message/get", None, token, tenant_b, {"id": self.member}), ok(None))
        self.assertEqual(api("GET", "/system/notify-message/page", None, token, tenant_b,
                             {"pageNo": 1, "pageSize": 10, "userId": self.user_id})["data"], {"list": [], "total": 0})
