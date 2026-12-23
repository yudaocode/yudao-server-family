"""System 邮件的 HTTP E2E（主实例）：账号、模板的增删改查与校验，发送的校验顺序、收件人组装、IGNORE/SUCCESS/FAILURE
日志，以及经真实 SMTP 投递后核对收到的邮件。

SMTP 服务端是本进程里用标准库写的最小实现（只绑 127.0.0.1 随机端口，明文 + AUTH PLAIN/LOGIN），不访问外部邮箱；
STARTTLS、隐式 TLS、证书校验与各阶段失败由 各端邮件单元测试覆盖。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：MailAccountServiceImpl（删除前校验没有模板，批量删除
不校验存在）、MailTemplateServiceImpl（编码唯一；参数名取标题再接内容里没有的；正文按 Jsoup 处理，`<pre>` 改 `<div>`）、
MailSendServiceImpl（模板 → 账号 → 参数 → 收件人；当前管理员的邮箱排最前，非法邮箱丢弃并去重；模板关闭只记 IGNORE；
标题替换参数后反转义 HTML 实体，日志里是模板原标题）、MailLogMapper（toMail 按 FIND_IN_SET 精确匹配）。
"""

import base64
import email
import email.policy
import os
import socket
import threading
import time
import unittest

from e2e_support import request, root_admin, run_sql, sql_string
from test_auth_login import UNAUTHORIZED, tenant_headers
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, api, error, granted_user, invalid, login_token, ok, tag

ACCOUNT_NOT_EXISTS = error(1_002_023_000, "邮箱账号不存在")
ACCOUNT_RELATE_TEMPLATE = error(1_002_023_001, "无法删除，该邮箱账号还有邮件模板")
TEMPLATE_NOT_EXISTS = error(1_002_024_000, "邮件模版不存在")
MAIL_NOT_EXISTS = error(1_002_025_001, "邮箱不存在")


def code_exists(code):
    return error(1_002_024_001, f"邮件模版 code({code}) 已存在")


def param_miss(key):
    return error(1_002_025_000, f"模板参数({key})缺失")


class SmtpSink:
    """最小 SMTP 服务端：EHLO 声明 AUTH PLAIN LOGIN，接受全部命令，记录每封邮件的信封与正文。"""

    def __init__(self):
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.port = self.server.getsockname()[1]
        self.messages = []
        self.lock = threading.Lock()
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        self.server.close()

    def _serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        reader = conn.makefile("rb")
        send = lambda line: conn.sendall(line.encode() + b"\r\n")  # noqa: E731
        envelope = {"from": None, "rcpt": [], "auth": None}
        try:
            send("220 sink ESMTP")
            while True:
                line = reader.readline()
                if not line:
                    return
                text = line.decode("utf-8", "replace").rstrip("\r\n")
                verb = text.split(" ", 1)[0].upper()
                if verb in ("EHLO", "HELO"):
                    conn.sendall(b"250-sink\r\n250 AUTH PLAIN LOGIN\r\n")
                elif verb == "AUTH":
                    parts = text.split()
                    if parts[1].upper() == "PLAIN":
                        envelope["auth"] = base64.b64decode(parts[2]).split(b"\0")[1:]
                    else:
                        send("334 VXNlcm5hbWU6")
                        user = base64.b64decode(reader.readline().strip())
                        send("334 UGFzc3dvcmQ6")
                        envelope["auth"] = [user, base64.b64decode(reader.readline().strip())]
                    send("235 ok")
                elif verb == "MAIL":
                    envelope["from"] = text[text.index("<") + 1:text.index(">")]
                    send("250 ok")
                elif verb == "RCPT":
                    envelope["rcpt"].append(text[text.index("<") + 1:text.index(">")])
                    send("250 ok")
                elif verb == "DATA":
                    send("354 go")
                    data = b""
                    while True:
                        chunk = reader.readline()
                        if chunk in (b".\r\n", b""):
                            break
                        data += chunk[1:] if chunk.startswith(b"..") else chunk
                    with self.lock:
                        self.messages.append({**envelope, "data": data})
                    envelope = {"from": None, "rcpt": [], "auth": envelope["auth"]}
                    send("250 queued")
                elif verb == "QUIT":
                    send("221 bye")
                    return
                else:
                    send("250 ok")
        finally:
            conn.close()


def account_body(port=25, **overrides):
    return {"mail": f"e2e{tag()}@example.com", "username": "user", "password": "pw", "host": os.getenv("E2E_MAIL_SMTP_HOST", "127.0.0.1"),
            "port": port, "sslEnable": False, "starttlsEnable": False, "timeout": 3000, **overrides}


def template_body(account_id, **overrides):
    return {"name": "e2e 模板", "code": "e2e_" + tag(), "accountId": account_id, "nickname": "芋道",
            "title": "你好 {name} &amp;lt;", "content": "<p>{name}，验证码 {code}</p>", "status": 0, "remark": "备注",
            **overrides}


def create(path, body):
    result = api("POST", path, body)
    assert result["code"] == 0, result
    return result["data"]


def wait_log(log_id, statuses=(10, 20)):
    for _ in range(50):
        got = api("GET", "/system/mail-log/get", query={"id": log_id})["data"]
        if got["sendStatus"] in statuses:
            return got
        time.sleep(0.1)
    raise AssertionError(f"邮件日志 {log_id} 没有完成发送：{got}")


class MailAccountTemplateTest(unittest.TestCase):
    maxDiff = None

    def test_account_crud_validation_and_permission(self):
        self.assertEqual(api("POST", "/system/mail-account/create", account_body(mail="bad")), invalid("必须是 Email 格式"))
        self.assertEqual(api("POST", "/system/mail-account/create", account_body(timeout=65536)),
                         invalid("SMTP 读取超时不能大于 65535"))
        self.assertEqual(api("POST", "/system/mail-account/create", account_body(timeout=-1)),
                         invalid("SMTP 读取超时不能小于 0"))
        self.assertEqual(api("POST", "/system/mail-account/create", account_body(sslEnable=None)),
                         invalid("是否开启 ssl 必填"))
        body = account_body()
        account_id = create("/system/mail-account/create", body)
        got = api("GET", "/system/mail-account/get", query={"id": account_id})["data"]
        self.assertEqual({k: v for k, v in got.items() if k != "createTime"}, {"id": account_id, **body})
        self.assertEqual(run_sql(f"SELECT ssl_enable + 0, password FROM system_mail_account WHERE id = {account_id};"),
                         [["0", "pw"]])
        self.assertEqual(api("PUT", "/system/mail-account/update", account_body()), ACCOUNT_NOT_EXISTS)
        update = account_body(id=account_id, sslEnable=True, port=465)
        self.assertEqual(api("PUT", "/system/mail-account/update", update), ok(True))
        got = api("GET", "/system/mail-account/get", query={"id": account_id})["data"]
        self.assertEqual((got["mail"], got["sslEnable"], got["port"]), (update["mail"], True, 465))
        page = api("GET", "/system/mail-account/page", query={"pageNo": 1, "pageSize": 10,
                                                              "mail": update["mail"]})["data"]
        self.assertEqual((page["total"], page["list"][0]["id"]), (1, account_id))
        _, _, username, password = granted_user(root_admin()["tenant_id"], [])
        token = login_token(root_admin()["tenant_id"], username, password)
        simple = api("GET", "/system/mail-account/simple-list", token=token)["data"]
        self.assertIn({"id": account_id, "mail": update["mail"]}, simple)
        self.assertEqual(api("GET", "/system/mail-account/list-all-simple", token=token)["data"], simple)
        self.assertEqual(api("POST", "/system/mail-account/create", account_body(), token=token), FORBIDDEN)
        self.assertEqual(request("GET", "/admin-api/system/mail-account/simple-list", headers=tenant_headers()),
                         UNAUTHORIZED)
        # 还有模板时不能删除；批量删除不校验存在
        template_id = create("/system/mail-template/create", template_body(account_id))
        self.assertEqual(api("DELETE", "/system/mail-account/delete", query={"id": account_id}), ACCOUNT_RELATE_TEMPLATE)
        self.assertEqual(api("DELETE", "/system/mail-account/delete-list", query={"ids": f"999999999,{account_id}"}),
                         ACCOUNT_RELATE_TEMPLATE)
        self.assertEqual(api("DELETE", "/system/mail-template/delete", query={"id": template_id}), ok(True))
        self.assertEqual(api("DELETE", "/system/mail-account/delete", query={"id": account_id}), ok(True))
        self.assertEqual(api("GET", "/system/mail-account/get", query={"id": account_id}), ok(None))
        self.assertEqual(api("DELETE", "/system/mail-account/delete", query={"id": account_id}), ACCOUNT_NOT_EXISTS)
        self.assertEqual(api("DELETE", "/system/mail-account/delete-list", query={"ids": f"{account_id},999999999"}),
                         ok(True))

    def test_template_crud_params_and_code_unique(self):
        account_id = create("/system/mail-account/create", account_body())
        self.assertEqual(api("POST", "/system/mail-template/create", template_body(account_id, title="")),
                         invalid("标题不能为空"))
        body = template_body(account_id, title="{b}{a}{b}", content="{c}{a}{c}")
        template_id = create("/system/mail-template/create", body)
        got = api("GET", "/system/mail-template/get", query={"id": template_id})["data"]
        self.assertEqual(got["params"], ["b", "a", "b", "c"])
        self.assertEqual({k: v for k, v in got.items() if k not in ("createTime", "params")}, {"id": template_id, **body})
        self.assertEqual(api("POST", "/system/mail-template/create", template_body(account_id, code=body["code"])),
                         code_exists(body["code"]))
        # 不校验账号是否存在
        other = create("/system/mail-template/create", template_body(999999999, status=1))
        self.assertEqual(api("PUT", "/system/mail-template/update", template_body(account_id)), TEMPLATE_NOT_EXISTS)
        self.assertEqual(api("PUT", "/system/mail-template/update",
                             template_body(account_id, id=other, code=body["code"])), code_exists(body["code"]))
        update = template_body(account_id, id=template_id, code=body["code"], nickname=None, remark=None, title="t",
                               content="{x}")
        self.assertEqual(api("PUT", "/system/mail-template/update", update), ok(True))
        got = api("GET", "/system/mail-template/get", query={"id": template_id})["data"]
        self.assertEqual((got["params"], got["nickname"], got["remark"], got["title"]), (["x"], "芋道", "备注", "t"))
        page = api("GET", "/system/mail-template/page", query={"pageNo": 1, "pageSize": 10, "code": body["code"]})
        self.assertEqual([item["id"] for item in page["data"]["list"]], [template_id])
        simple = [item["id"] for item in api("GET", "/system/mail-template/simple-list")["data"]]
        self.assertIn(template_id, simple)
        self.assertNotIn(other, simple)
        self.assertEqual(api("DELETE", "/system/mail-template/delete-list", query={"ids": f"{template_id},{other}"}),
                         ok(True))
        self.assertEqual(api("DELETE", "/system/mail-template/delete", query={"id": template_id}), TEMPLATE_NOT_EXISTS)


class MailSendTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.sink = SmtpSink()

    @classmethod
    def tearDownClass(cls):
        cls.sink.close()

    def setUp(self):
        self.account = account_body(port=self.sink.port)
        self.account_id = create("/system/mail-account/create", self.account)

    def send(self, code, **overrides):
        body = {"toMails": ["to@example.com"], "templateCode": code, "templateParams": {"name": "张三", "code": "1234"},
                **overrides}
        return api("POST", "/system/mail-template/send-mail", body)

    def test_validation_order(self):
        self.assertEqual(self.send("nope" + tag(), toMails=[]), invalid("接收邮箱不能为空"))
        self.assertEqual(self.send("nope" + tag()), TEMPLATE_NOT_EXISTS)
        orphan = template_body(999999999)
        create("/system/mail-template/create", orphan)
        self.assertEqual(self.send(orphan["code"], templateParams={}), ACCOUNT_NOT_EXISTS)
        body = template_body(self.account_id)
        create("/system/mail-template/create", body)
        code = body["code"]
        self.assertEqual(self.send(code, templateParams={"name": "x"}), param_miss("code"))
        self.assertEqual(self.send(code, templateParams=None), SYSTEM_ERROR)
        before = run_sql(f"SELECT COUNT(*) FROM system_mail_log WHERE template_code = {sql_string(code)};")
        self.assertEqual(self.send(code, toMails=["bad", None, "a@b"]), MAIL_NOT_EXISTS)
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_mail_log WHERE template_code = {sql_string(code)};"),
                         before)

    def test_ignore_when_template_disabled(self):
        body = template_body(self.account_id, status=1)
        create("/system/mail-template/create", body)
        log_id = self.send(body["code"], ccMails=["cc@example.com", "bad"])["data"]
        got = api("GET", "/system/mail-log/get", query={"id": log_id})["data"]
        self.assertEqual({k: got[k] for k in ("toMails", "ccMails", "bccMails", "fromMail", "templateTitle",
                                               "templateNickname", "templateContent", "templateParams", "sendStatus",
                                               "sendTime", "userType")},
                         {"toMails": ["to@example.com"], "ccMails": ["cc@example.com"], "bccMails": [],
                          "fromMail": self.account["mail"], "templateTitle": "你好 {name} &amp;lt;",
                          "templateNickname": "芋道", "templateContent": "<p>张三，验证码 1234</p>",
                          "templateParams": {"name": "张三", "code": "1234"}, "sendStatus": 30, "sendTime": None,
                          "userType": 2})
        self.assertEqual(got["userId"], root_admin()["user_id"])
        self.assertEqual(run_sql(f"SELECT to_mails, cc_mails, bcc_mails FROM system_mail_log WHERE id = {log_id};"),
                         [["to@example.com", "cc@example.com", ""]])

    def test_delivery_and_log(self):
        # 当前管理员的邮箱排在收件人最前，重复与非法的地址丢弃
        admin_mail = f"admin{tag()}@example.com"
        run_sql(f"UPDATE system_users SET email = '{admin_mail}' WHERE id = {root_admin()['user_id']};")
        try:
            content = ('<pre class="x"><code class="y">{code}</code></pre><p title=\'{name}\'>&nbsp;{name}'
                       '<script>var a = "{code}";</script>')
            body = template_body(self.account_id, content=content)
            create("/system/mail-template/create", body)
            log_id = self.send(body["code"], toMails=["to@example.com", admin_mail, "bad", "to@example.com"],
                               ccMails=["cc@example.com"], bccMails=["bcc@example.com", "bcc@example.com"])["data"]
            got = wait_log(log_id)
        finally:
            run_sql(f"UPDATE system_users SET email = '' WHERE id = {root_admin()['user_id']};")
        self.assertEqual((got["sendStatus"], got["sendException"]), (10, None))
        self.assertEqual(got["toMails"], [admin_mail, "to@example.com"])
        self.assertEqual(got["bccMails"], ["bcc@example.com"])
        # 形如 <唯一串@域>（JavaMail 是 <哈希.序号.毫秒@本机名>），与邮件头里的一致，不超过 send_message_id 列宽
        self.assertRegex(got["sendMessageId"], r"\A<[^<>@\s]+@[^<>@\s]+>\Z")
        self.assertLessEqual(len(got["sendMessageId"]), 255)
        self.assertIsInstance(got["sendTime"], int)
        html = ('<div><code>1234</code></div><p title="张三">&nbsp;张三<script>var a = "1234";</script></p>')
        self.assertEqual(got["templateContent"], html)
        message = next(m for m in self.sink.messages if got["sendMessageId"].encode() in m["data"])
        self.assertEqual(message["auth"], [b"user", b"pw"])
        self.assertEqual(message["from"], self.account["mail"])
        self.assertEqual(message["rcpt"], [admin_mail, "to@example.com", "cc@example.com", "bcc@example.com"])
        parsed = email.message_from_bytes(message["data"], policy=email.policy.default)
        self.assertEqual(str(parsed["Subject"]), "你好 张三 <")  # 先 &amp; → &，再 &lt; → <
        self.assertEqual((parsed["From"].addresses[0].display_name, parsed["From"].addresses[0].addr_spec),
                         ("芋道", self.account["mail"]))
        self.assertEqual(str(parsed["To"]), f"{admin_mail}, to@example.com")
        self.assertEqual(str(parsed["Cc"]), "cc@example.com")
        self.assertIsNone(parsed["Bcc"])
        self.assertEqual(parsed["Message-ID"], got["sendMessageId"])
        part = next(p for p in parsed.walk() if p.get_content_type() == "text/html")
        self.assertEqual(part.get_content(), html)
        # toMail 按 FIND_IN_SET 精确匹配
        page = api("GET", "/system/mail-log/page", query={"pageNo": 1, "pageSize": 10, "toMail": admin_mail})["data"]
        self.assertEqual([item["id"] for item in page["list"]], [log_id])
        page = api("GET", "/system/mail-log/page", query={"pageNo": 1, "pageSize": 10, "toMail": admin_mail[1:]})["data"]
        self.assertEqual(page["total"], 0)
        # 按 Hutool StrUtil.isNotBlank 判断：NBSP、全角空格、U+FEFF 也算空白，不加条件；零宽空格 U+200B 不算空白
        for blank in ("\u00a0", "\u3000", "\ufeff", " \t"):
            page = api("GET", "/system/mail-log/page", query={"pageNo": 1, "pageSize": 1, "toMail": blank,
                                                              "templateId": got["templateId"]})["data"]
            self.assertEqual(page["total"], 1, repr(blank))
        page = api("GET", "/system/mail-log/page", query={"pageNo": 1, "pageSize": 1, "toMail": "\u200b",
                                                          "templateId": got["templateId"]})["data"]
        self.assertEqual(page["total"], 0)

    def test_blank_username_and_long_headers(self):
        # Hutool MailAccount#defaultIfEmpty：用户名 StrUtil.isBlank 时用发件邮箱认证（Hutool 6.0.0-M22 + Angus Mail 2.0.5
        # 实跑：output/go/mail-smtp-probe 的 blank_user）；收件人与中文长主题按 JavaMail 的宽度折行（long_headers）
        account = account_body(port=self.sink.port, username="\u3000 ")
        account_id = create("/system/mail-account/create", account)
        title = "这是一封很长的中文主题，用来观察 MIME 编码后的折行方式，包含 ASCII words and 标点！{name}"
        body = template_body(account_id, title=title)
        create("/system/mail-template/create", body)
        to = [f"receiver-number-{i}@mail.example.org" for i in range(6)]
        got = wait_log(self.send(body["code"], toMails=to)["data"])
        self.assertEqual((got["sendStatus"], got["sendException"]), (10, None))
        message = next(m for m in self.sink.messages if got["sendMessageId"].encode() in m["data"])
        self.assertEqual(message["auth"], [account["mail"].encode(), b"pw"])
        head = message["data"].split(b"\r\n\r\n", 1)[0].decode()
        self.assertIn("To: receiver-number-0@mail.example.org, receiver-number-1@mail.example.org,\r\n"
                      "\treceiver-number-2@mail.example.org,\r\n\treceiver-number-3@mail.example.org,\r\n"
                      "\treceiver-number-4@mail.example.org,\r\n\treceiver-number-5@mail.example.org\r\n", head)
        # Message-ID 的长度取决于本机名，不参与行宽检查
        self.assertTrue(all(len(line) <= 76 for line in head.split("\r\n") if not line.startswith("Message-ID:")), head)
        parsed = email.message_from_bytes(message["data"], policy=email.policy.default)
        self.assertEqual(str(parsed["Subject"]), title.replace("{name}", "张三"))

    def test_failure_is_logged(self):
        closed = socket.socket()
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        closed.close()
        account = account_body(port=port, username="user" + tag(), password="pw" + tag())
        account_id = create("/system/mail-account/create", account)
        body = template_body(account_id)
        create("/system/mail-template/create", body)
        log_id = self.send(body["code"])["data"]
        got = wait_log(log_id)
        self.assertEqual((got["sendStatus"], got["sendMessageId"]), (20, None))
        # Java 记根因的类名与原文（getRootCauseMessage：ConnectException: Connection refused）。文案可以不同，
        # 但要写明是连接被拒绝，并且只有一行，不带账号、口令和服务器地址
        self.assertRegex(got["sendException"], r"\A.*(Connection refused|拒绝连接).*\Z")
        for value in (account["mail"], account["username"], account["password"], account["host"], str(port)):
            self.assertNotIn(value, got["sendException"])
        self.assertIsInstance(got["sendTime"], int)
        self.assertEqual(api("GET", "/system/mail-log/page", query={"pageNo": 1, "pageSize": 1, "sendStatus": 20,
                                                                    "templateId": got["templateId"]})["data"]["total"], 1)


if __name__ == "__main__":
    unittest.main()
