"""System 站内信的 HTTP E2E（主实例）：模板的增删改查、参数名解析与编码唯一，发送时模板参数的顺序、类型与格式化，
「我的站内信」的未读列表、计数与标记已读。通知公告见 test_system_notice.py。断言沿用 e2e/go/test_system_notify.py（同一 Java 基线）。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- NotifyTemplateServiceImpl（参数名按预编译的 `\\{(.*?)}` 不带 DOTALL 解析；更新时 id 为 null 报模板不存在；编码唯一）、
  NotifySendServiceImpl（模板关闭时返回 null；参数逐个校验不为 null；StrUtil.format 按 Map 顺序依次替换）、
  NotifyMessageServiceImpl、NotifyMessageMapper（标记已读只改当前用户未读的；未读列表 selectListLimitN）
- NotifyTemplateDO 标注 @TenantIgnore；NotifyMessageDO 按租户隔离；template_params 是 varchar(255) NOT NULL
- 模板参数的读取、toString 与写回 JSON 来自 Jackson 2.21.4、hutool 5.8.48 实跑（output/go/notify-probe）
- 有意差异（nodejs/AGENTS.md 第 13 节）：模板按编码每次查库（Java 经 Redis 缓存）
"""

import time
import unittest

from e2e_support import create_tenant, is_postgres, request, root_admin, run_sql, sql_string
from test_auth_login import UNAUTHORIZED, bearer, tenant_headers
from test_infra_apilog import access_rows, select_hex, ua_marker
from test_system_admin import (FORBIDDEN, SYSTEM_ERROR, api, count, error, granted_user, invalid, login_token, ok,
                               root_token, tag)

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


class NotifyTemplateTest(unittest.TestCase):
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
        if is_postgres():  # PostgreSQL 上 @KeySequence 取序列值覆盖请求里的编号，同一编号再建照常成功（同 e2e/go）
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


class NotifySendTest(unittest.TestCase):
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


class MyNotifyMessageTest(unittest.TestCase):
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
