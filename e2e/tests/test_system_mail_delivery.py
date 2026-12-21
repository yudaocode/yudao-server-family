"""邮件账号、模板、日志与发送的 HTTP E2E。

发送用例复用公共 SMTP 服务，也可接入本地 Mailpit（E2E_MAILPIT_URL=主机:SMTP端口,http://主机:API端口，明文 + AUTH）。
断言来源（Java 基线 9be291b8）：MailAccountController、MailTemplateController、MailLogController，
MailTemplateServiceImpl#parseTemplateTitleAndContentParams/formatMailTemplateContent，
MailSendServiceImpl#sendSingleMail/formatMailTitle，MailLogMapper#selectPage（toMail 为 FIND_IN_SET）。
"""

import email
import email.policy
import json
import os
import secrets
import time
import unittest
import urllib.parse
import urllib.request

from e2e_support import bcrypt_hash, request, root_admin, run_sql, sql_string
from test_auth_login import bearer, login
from test_system_mail import SmtpSink
from support.workflow_fixtures import ok

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
DOMAIN = "e2e-mail.example"


def mailpit():
    value = os.environ.get("E2E_MAILPIT_URL") or None
    if value is None:
        return None
    smtp, api = value.split(",", 1)
    host, port = smtp.rsplit(":", 1)
    return {"host": host, "port": int(port), "api": api.rstrip("/")}


def mailpit_get(path):
    with _OPENER.open(mailpit()["api"] + path, timeout=15) as response:
        return response.read().decode("utf-8")


def admin_headers():
    return bearer(ok(login())["accessToken"])


def account_body(mail, host, port):
    return {"mail": mail, "username": "e2e-user", "password": "e2e-placeholder", "host": host, "port": port,
            "sslEnable": False, "starttlsEnable": False, "timeout": 5000}


def template_body(code, account_id, status=0):
    return {"name": code, "code": code, "accountId": account_id, "nickname": "E2E 发件人",
            "title": "{name} 的 &amp; 报告", "status": status,
            "content": "<p>你好 {name}，验证码 {code}</p><pre class=\"lang\"><code class=\"x\">{code}</code></pre>"}


class MailTest(unittest.TestCase):
    maxDiff = None

    def test_account_template_validation_and_delete_rules(self):
        headers = admin_headers()
        suffix = secrets.token_hex(3)
        mail = f"acct-{suffix}@{DOMAIN}"
        body = request("POST", "/admin-api/system/mail-account/create", headers=headers,
                       body=account_body("not-mail", "127.0.0.1", 25))
        self.assertEqual((body["code"], body["msg"]), (400, "请求参数不正确:必须是 Email 格式"))
        bad = account_body(mail, "127.0.0.1", 25)
        bad["timeout"] = -1
        body = request("POST", "/admin-api/system/mail-account/create", headers=headers, body=bad)
        self.assertEqual(body["msg"], "请求参数不正确:SMTP 读取超时不能小于 0")
        account_id = ok(request("POST", "/admin-api/system/mail-account/create", headers=headers,
                                body=account_body(mail, "127.0.0.1", 25)))
        got = ok(request("GET", f"/admin-api/system/mail-account/get?id={account_id}", headers=headers))
        self.assertEqual((got["mail"], got["password"], got["timeout"]), (mail, "e2e-placeholder", 5000))
        page = ok(request("GET", "/admin-api/system/mail-account/page?pageNo=1&pageSize=10&mail="
                          + urllib.parse.quote(f"acct-{suffix}") + "&username=&createTime=", headers=headers))
        self.assertEqual([item["id"] for item in page["list"]], [account_id])

        code = f"e2e-mail-{suffix}"
        template_id = ok(request("POST", "/admin-api/system/mail-template/create", headers=headers,
                                 body=template_body(code, account_id)))
        got = ok(request("GET", f"/admin-api/system/mail-template/get?id={template_id}", headers=headers))
        self.assertEqual(got["params"], ["name", "code"])
        body = request("POST", "/admin-api/system/mail-template/create", headers=headers,
                       body=template_body(code, account_id))
        self.assertEqual((body["code"], body["msg"]), (1002024001, f"邮件模版 code({code}) 已存在"))
        body = request("DELETE", f"/admin-api/system/mail-account/delete?id={account_id}", headers=headers)
        self.assertEqual((body["code"], body["msg"]), (1002023001, "无法删除，该邮箱账号还有邮件模板"))

        # 无权限用户：分页 403，精简列表只要求登录
        root = root_admin()
        username, password = "e2emlp" + suffix, "Pw-" + secrets.token_hex(6)
        run_sql("INSERT INTO system_users (username, password, nickname, status, tenant_id) VALUES "
                f"({sql_string(username)}, {sql_string(bcrypt_hash(password))}, 'e2e', 0, {root['tenant_id']});")
        plain = bearer(ok(login(username, password))["accessToken"])
        self.assertEqual(request("GET", "/admin-api/system/mail-template/page?pageNo=1&pageSize=10",
                                 headers=plain)["code"], 403)
        simple = ok(request("GET", "/admin-api/system/mail-template/simple-list", headers=plain))
        self.assertIn({"id": template_id, "name": code, "code": code}, simple)

        ok(request("DELETE", f"/admin-api/system/mail-template/delete?id={template_id}", headers=headers))
        ok(request("DELETE", f"/admin-api/system/mail-account/delete?id={account_id}", headers=headers))
        body = request("GET", f"/admin-api/system/mail-account/get?id={account_id}", headers=headers)
        self.assertIsNone(ok(body))

    def test_send_mail_through_local_smtp(self):
        headers = admin_headers()
        root = root_admin()
        suffix = secrets.token_hex(3)
        admin_mail = f"root-{suffix}@{DOMAIN}"
        run_sql(f"UPDATE system_users SET email = {sql_string(admin_mail)} WHERE id = {root['user_id']};")
        self.addCleanup(run_sql, f"UPDATE system_users SET email = '' WHERE id = {root['user_id']};")
        server = mailpit()
        if not server:
            sink = SmtpSink()
            self.addCleanup(sink.close)
            server = {"host": os.getenv("E2E_MAIL_SMTP_HOST", "127.0.0.1"), "port": sink.port}
        sender = f"sender-{suffix}@{DOMAIN}"
        account_id = ok(request("POST", "/admin-api/system/mail-account/create", headers=headers,
                                body=account_body(sender, server["host"], server["port"])))
        code = f"e2e-send-{suffix}"
        ok(request("POST", "/admin-api/system/mail-template/create", headers=headers,
                   body=template_body(code, account_id)))
        to = f"to-{suffix}@{DOMAIN}"
        send = {"toMails": [to, "bad", to], "ccMails": [f"cc-{suffix}@{DOMAIN}"],
                "bccMails": [f"bcc-{suffix}@{DOMAIN}"], "templateCode": code,
                "templateParams": {"name": "芋艿", "code": "2468"}}
        body = request("POST", "/admin-api/system/mail-template/send-mail", headers=headers,
                       body={**send, "templateParams": {"name": "x"}})
        self.assertEqual((body["code"], body["msg"]), (1002025000, "模板参数(code)缺失"))
        log_id = ok(request("POST", "/admin-api/system/mail-template/send-mail", headers=headers, body=send))

        log = None
        for _ in range(100):
            log = ok(request("GET", f"/admin-api/system/mail-log/get?id={log_id}", headers=headers))
            if log["sendStatus"] != 0:
                break
            time.sleep(0.2)
        self.assertEqual(log["sendStatus"], 10, log)
        self.assertEqual(log["toMails"], [admin_mail, to])
        self.assertEqual(log["templateTitle"], "{name} 的 &amp; 报告")
        html = "<p>你好 芋艿，验证码 2468</p><div><code>2468</code></div>"
        self.assertEqual(log["templateContent"], html)
        message_id = log["sendMessageId"].strip("<>")

        if "api" in server:
            messages = json.loads(mailpit_get("/api/v1/messages?limit=500"))["messages"]
            summary = next(item for item in messages if item["MessageID"] == message_id)
            self.assertEqual(summary["Subject"], "芋艿 的 & 报告")
            self.assertEqual(summary["From"], {"Name": "E2E 发件人", "Address": sender})
            self.assertEqual([item["Address"] for item in summary["To"]], [admin_mail, to])
            self.assertEqual([item["Address"] for item in summary["Bcc"]], [f"bcc-{suffix}@{DOMAIN}"])
            detail = json.loads(mailpit_get(f"/api/v1/message/{summary['ID']}"))
            self.assertEqual(detail["HTML"].rstrip(), html)
        else:
            message = next(item for item in sink.messages if message_id.encode() in item["data"])
            parsed = email.message_from_bytes(message["data"], policy=email.policy.default)
            self.assertEqual(str(parsed["Subject"]), "芋艿 的 & 报告")
            author = parsed["From"].addresses[0]
            self.assertEqual((author.display_name, author.addr_spec), ("E2E 发件人", sender))
            self.assertEqual([address.addr_spec for address in parsed["To"].addresses], [admin_mail, to])
            self.assertEqual(message["rcpt"], [admin_mail, to, f"cc-{suffix}@{DOMAIN}", f"bcc-{suffix}@{DOMAIN}"])
            self.assertIsNone(parsed["Bcc"])
            part = next(item for item in parsed.walk() if item.get_content_type() == "text/html")
            self.assertEqual(part.get_content().rstrip(), html)

        # toMail 精确匹配逗号列表中的一项
        def log_ids(to_mail):
            page = ok(request("GET", "/admin-api/system/mail-log/page?pageNo=1&pageSize=50&toMail="
                              + urllib.parse.quote(to_mail) + f"&accountId={account_id}", headers=headers))
            return [item["id"] for item in page["list"]]

        self.assertEqual(log_ids(to), [log_id])
        self.assertEqual(log_ids(f"to-{suffix}"), [])

        # 模板关闭：日志为 IGNORE（30），不发送
        ok(request("PUT", "/admin-api/system/mail-template/update", headers=headers,
                   body={**template_body(code, account_id, status=1),
                         "id": ok(request("GET", "/admin-api/system/mail-template/page?pageNo=1&pageSize=1&code="
                                          + code, headers=headers))["list"][0]["id"]}))
        ignored = ok(request("POST", "/admin-api/system/mail-template/send-mail", headers=headers, body=send))
        log = ok(request("GET", f"/admin-api/system/mail-log/get?id={ignored}", headers=headers))
        self.assertEqual((log["sendStatus"], log["sendTime"]), (30, None))


if __name__ == "__main__":
    unittest.main()
