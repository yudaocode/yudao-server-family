"""短信渠道、模板、日志、回调与短信验证码登录/找回密码的 HTTP E2E。

本用例不访问任何云厂商：渠道只用不联网校验模板的「调试(钉钉)」与华为云，发送前把渠道关闭（日志记为 IGNORE）；
验证码用例先关闭种子渠道 4（承载 admin-sms-login / admin-reset-password 模板），验证码从本轮专用库读取。
日志及凭据契约：验证码短信的日志遮蔽验证码，认证接口的访问日志不记 code（Java 原样记录）。
断言来源（Java 基线 9be291b8）：SmsChannelController、SmsTemplateController、SmsLogController、SmsCallbackController，
SmsTemplateServiceImpl#validateApiTemplate/parseTemplateContentParams，SmsSendServiceImpl#sendSingleSms，
SmsCodeServiceImpl#createSmsCode/validateSmsCode0/useSmsCode，AdminAuthServiceImpl#sendSmsCode/smsLogin/resetPassword。
"""

import json
import secrets
import time
import unittest
import urllib.parse

from e2e_support import bcrypt_hash, request, root_admin, run_sql, sql_string
from test_auth_login import bearer, captcha_enabled, login, solve_block_puzzle, tenant_headers
from test_system_excel_roundtrip import read_xlsx
from support.workflow_fixtures import ok


def admin_headers():
    return bearer(ok(login())["accessToken"])


def channel_body(signature, code, status=0, api_key="e2e-token", api_secret="e2e-secret"):
    return {"signature": signature, "code": code, "status": status, "remark": "e2e-sms", "apiKey": api_key,
            "apiSecret": api_secret, "callbackUrl": "https://example.com/sms/callback"}


def template_body(code, channel_id, api_template_id="4383920", status=0):
    return {"type": 2, "status": status, "code": code, "name": code + " 名称", "content": "您好 {name}，验证码 {code}",
            "remark": "e2e", "apiTemplateId": api_template_id, "channelId": channel_id}


def create_plain_user(prefix):
    root = root_admin()
    username, password = prefix + secrets.token_hex(3), "Pw-" + secrets.token_hex(6)
    run_sql("INSERT INTO system_users (username, password, nickname, status, tenant_id) VALUES "
            f"({sql_string(username)}, {sql_string(bcrypt_hash(password))}, 'e2e', 0, {root['tenant_id']});")
    return username, password


def export(headers, path, filename):
    status, response_headers, content = request("GET", path, headers=headers, raw=True)
    assert status == 200, content
    # Java ExcelUtils.write 在 doWrite 后追加响应头，流已提交时没有该头。
    # 始终解析工作簿并检查内容，有文件名时再校验其编码。
    disposition = response_headers.get("Content-Disposition")
    if disposition is not None:
        assert disposition == "attachment;filename=" + urllib.parse.quote_plus(filename), disposition
    return read_xlsx(content)


class SmsTest(unittest.TestCase):
    maxDiff = None

    def test_channel_template_log_callback_and_exports(self):
        headers = admin_headers()
        suffix = secrets.token_hex(3)
        bad = channel_body("E2E", "DEBUG_DING_TALK")
        bad["code"] = None
        body = request("POST", "/admin-api/system/sms-channel/create", headers=headers, body=bad)
        self.assertEqual((body["code"], body["msg"]), (400, "请求参数不正确:渠道编码不能为空"))
        ding = ok(request("POST", "/admin-api/system/sms-channel/create", headers=headers,
                          body=channel_body("钉钉" + suffix, "DEBUG_DING_TALK")))
        huawei = ok(request("POST", "/admin-api/system/sms-channel/create", headers=headers,
                            body=channel_body("华为" + suffix, "HUAWEI", api_key="hwKey 8824000001")))
        got = ok(request("GET", f"/admin-api/system/sms-channel/get?id={huawei}", headers=headers))
        self.assertEqual((got["apiKey"], got["apiSecret"], got["status"]), ("hwKey 8824000001", "e2e-secret", 0))

        code = f"e2e-sms-{suffix}"
        template_id = ok(request("POST", "/admin-api/system/sms-template/create", headers=headers,
                                 body=template_body(code, ding)))
        got = ok(request("GET", f"/admin-api/system/sms-template/get?id={template_id}", headers=headers))
        self.assertEqual((got["params"], got["channelCode"]), (["name", "code"], "DEBUG_DING_TALK"))
        body = request("POST", "/admin-api/system/sms-template/create", headers=headers,
                       body=template_body(code, ding))
        self.assertEqual((body["code"], body["msg"]), (1002012001, f"已经存在编码为【{code}】的短信模板"))
        body = request("POST", "/admin-api/system/sms-template/create", headers=headers,
                       body=template_body(code + "-hw", huawei, api_template_id="only-one-part"))
        self.assertEqual((body["code"], body["msg"]),
                         (1002012002, "短信 API 模板调用失败，原因是：IllegalArgumentException: 格式不正确，需要满足：apiTemplateId sender"))
        hw_template = ok(request("POST", "/admin-api/system/sms-template/create", headers=headers,
                                 body=template_body(code + "-hw", huawei, api_template_id="tpl 8824000001")))

        # 关闭渠道后不能再建模板；发送只记 IGNORE，不访问渠道
        for channel_id, signature, channel_code in ((ding, "钉钉", "DEBUG_DING_TALK"),
                                                    (huawei, "华为", "HUAWEI")):
            update = {**channel_body(signature + suffix, channel_code, status=1), "id": channel_id,
                      "apiKey": "hwKey 8824000001" if channel_code == "HUAWEI" else "e2e-token"}
            ok(request("PUT", "/admin-api/system/sms-channel/update", headers=headers, body=update))
        body = request("POST", "/admin-api/system/sms-template/create", headers=headers,
                       body=template_body(code + "-x", ding))
        self.assertEqual((body["code"], body["msg"]), (1002011001, "短信渠道不处于开启状态，不允许选择"))
        mobile = "139" + str(secrets.randbelow(10 ** 8)).zfill(8)
        body = request("POST", "/admin-api/system/sms-template/send-sms", headers=headers,
                       body={"mobile": mobile, "templateCode": code, "templateParams": {"name": "x"}})
        self.assertEqual((body["code"], body["msg"]), (1002013001, "模板参数(code)缺失"))
        log_ids = []
        for template_code in (code, code + "-hw"):
            log_ids.append(ok(request("POST", "/admin-api/system/sms-template/send-sms", headers=headers,
                                      body={"mobile": mobile, "templateCode": template_code,
                                            "templateParams": {"name": "芋道", "code": 1234}})))
        log = ok(request("GET", f"/admin-api/system/sms-log/get?id={log_ids[0]}", headers=headers))
        self.assertEqual((log["sendStatus"], log["sendTime"], log["receiveStatus"]), (30, None, 0))
        self.assertEqual((log["templateContent"], log["templateParams"]),
                         ("您好 芋道，验证码 1234", {"name": "芋道", "code": 1234}))
        self.assertEqual((log["userType"], log["userId"], log["channelCode"]), (2, None, "DEBUG_DING_TALK"))
        page = ok(request("GET", f"/admin-api/system/sms-log/page?pageNo=1&pageSize=10&mobile={mobile}"
                          "&sendStatus=30", headers=headers))
        self.assertEqual(sorted(item["id"] for item in page["list"]), sorted(log_ids))

        # SmsLogServiceImpl.updateSmsReceiveResult 在 out_id 为 0 时才按流水号匹配。
        # 此处测未知流水号，跨渠道回执另见 test_receipt_only_updates_logs_of_the_same_channel。
        callback = [{"phone_number": mobile, "report_time": "2026-12-05 10:11:12", "success": True,
                     "err_code": "DELIVERED", "err_msg": "ok", "biz_id": "e2e-unknown", "out_id": "0"}]
        self.assertEqual(request("POST", "/admin-api/system/sms/callback/aliyun", body=callback),
                         {"code": 0, "data": True, "msg": ""})
        log = ok(request("GET", f"/admin-api/system/sms-log/get?id={log_ids[0]}", headers=headers))
        self.assertEqual(log["receiveStatus"], 0)

        # 导出
        names, rows = export(headers, f"/admin-api/system/sms-log/export-excel?mobile={mobile}", "短信日志.xls")
        self.assertEqual(names, ["数据"])
        self.assertEqual(len(rows), 3)
        self.assertEqual([cell[1] for cell in rows[0][:3]], ["编号", "短信渠道编号", "短信渠道编码"])
        row = next(r for r in rows[1:] if r[0] == ("s", str(log_ids[0])))
        self.assertEqual(row[2], ("s", "DEBUG_DING_TALK"))
        self.assertEqual(row[5], ("s", "通知"))
        self.assertEqual(row[7][0], "s")
        self.assertEqual(json.loads(row[7][1]), {"code": 1234, "name": "芋道"})
        self.assertEqual((row[11], row[12]), (("s", "管理员"), ("s", "不发送")))
        names, rows = export(headers, "/admin-api/system/sms-template/export-excel?code=" + code, "短信模板.xls")
        self.assertEqual(len(rows), 3)
        row = next(r for r in rows[1:] if r[0] == ("s", str(hw_template)))
        self.assertEqual([cell[1] for cell in row[1:4]] + [row[9][1]], ["通知", "开启", code + "-hw", "华为云"])

        # 无权限用户：分页 403，精简列表只要求登录
        username, password = create_plain_user("e2esmsp")
        plain = bearer(ok(login(username, password))["accessToken"])
        self.assertEqual(request("GET", "/admin-api/system/sms-log/page?pageNo=1&pageSize=10",
                                 headers=plain)["code"], 403)
        self.assertEqual(request("POST", "/admin-api/system/sms-template/send-sms", headers=plain,
                                 body={"mobile": mobile, "templateCode": code, "templateParams": {}})["code"], 403)
        simple = ok(request("GET", "/admin-api/system/sms-channel/simple-list", headers=plain))
        self.assertIn(ding, [item["id"] for item in simple])

        # 删除：渠道还有模板时拒绝
        body = request("DELETE", f"/admin-api/system/sms-channel/delete?id={ding}", headers=headers)
        self.assertEqual((body["code"], body["msg"]), (1002011002, "无法删除，该短信渠道还有短信模板"))
        ok(request("DELETE", f"/admin-api/system/sms-template/delete-list?ids={template_id},{hw_template}",
                   headers=headers))
        ok(request("DELETE", f"/admin-api/system/sms-channel/delete-list?ids={ding},{huawei}", headers=headers))
        self.assertIsNone(ok(request("GET", f"/admin-api/system/sms-channel/get?id={ding}", headers=headers)))

    def test_sms_code_login_and_reset_password(self):
        root = root_admin()
        # 种子渠道 4（调试钉钉）带真实形态的机器人令牌：关闭它，验证码短信只记 IGNORE、不出网
        run_sql("UPDATE system_sms_channel SET status = 1 WHERE id = 4;")
        self.addCleanup(run_sql, "UPDATE system_sms_channel SET status = 0 WHERE id = 4;")
        username, password = create_plain_user("e2esmsu")
        mobile = "138" + str(secrets.randbelow(10 ** 8)).zfill(8)
        run_sql(f"UPDATE system_users SET mobile = '{mobile}' WHERE username = {sql_string(username)};")
        ip = "10.%d.%d.%d" % tuple(secrets.randbelow(250) + 1 for _ in range(3))
        headers = {**tenant_headers(), "X-Forwarded-For": ip}

        def post(path, body):
            return request("POST", "/admin-api/system/auth/" + path, headers=headers, body=body)

        def latest_code():
            return run_sql(f"SELECT code FROM system_sms_code WHERE mobile = '{mobile}' ORDER BY id DESC LIMIT 1;")[0][0]

        body = post("send-sms-code", {"mobile": "123", "scene": 21})
        self.assertEqual((body["code"], body["msg"]), (400, "请求参数不正确:手机号格式不正确"))
        body = post("send-sms-code", {"mobile": "13800000000", "scene": 21})
        self.assertEqual((body["code"], body["msg"]), (1002000007, "手机号不存在"))
        self.assertEqual(post("send-sms-code", {"mobile": mobile, "scene": 21}), {"code": 0, "data": True, "msg": ""})
        code = latest_code()
        self.assertEqual(len(code), 6)
        log = run_sql(f"SELECT template_code, send_status FROM system_sms_log WHERE mobile = '{mobile}' "
                      "ORDER BY id DESC LIMIT 1;")
        self.assertEqual(log, [["admin-sms-login", "30"]])
        # 短信日志遮蔽验证码（Java 原样记录）
        content, params = run_sql(f"SELECT template_content, template_params FROM system_sms_log "
                                  f"WHERE mobile = '{mobile}' ORDER BY id DESC LIMIT 1;")[0]
        self.assertNotIn(code, content + params)
        self.assertEqual(json.loads(params), {"code": "******"})
        body = post("send-sms-code", {"mobile": mobile, "scene": 21})
        self.assertEqual((body["code"], body["msg"]), (1002014005, "短信发送过于频繁"))

        wrong = "000000" if code != "000000" else "000001"
        body = post("sms-login", {"mobile": mobile, "code": wrong})
        self.assertEqual((body["code"], body["msg"]), (1002014000, "验证码不存在"))
        token = ok(post("sms-login", {"mobile": mobile, "code": code}))["accessToken"]
        info = ok(request("GET", "/admin-api/system/auth/get-permission-info", headers=bearer(token)))
        self.assertEqual(info["user"]["nickname"], "e2e")
        logs = run_sql(f"SELECT log_type, result, user_ip FROM system_login_log WHERE tenant_id = {root['tenant_id']} "
                       f"AND username = '{mobile}' ORDER BY id DESC LIMIT 1;")
        self.assertEqual(logs, [["103", "0", ip]])
        body = post("sms-login", {"mobile": mobile, "code": code})
        self.assertEqual((body["code"], body["msg"]), (1002014002, "验证码已使用"))

        # 找回密码：开启验证码时需要先过滑块
        send = {"mobile": mobile, "scene": 23}
        if captcha_enabled():
            body = post("send-sms-code", send)
            self.assertEqual((body["code"], body["msg"]), (400, "请求参数不正确:验证码不能为空"))
            body = post("send-sms-code", {**send, "captchaVerification": "e2e-bogus"})
            self.assertEqual(body["code"], 1002000008, body)
            send["captchaVerification"] = solve_block_puzzle()
        ok(post("send-sms-code", send))
        reset_code = latest_code()
        body = post("reset-password", {"mobile": mobile, "code": reset_code, "password": "ab"})
        self.assertEqual(body["msg"], "请求参数不正确:密码长度为 4-16 位")
        self.assertEqual(post("reset-password", {"mobile": mobile, "code": reset_code, "password": "NewPw-1234"}),
                         {"code": 0, "data": True, "msg": ""})
        self.assertEqual(login(username, password)["code"], 1002000000)
        ok(login(username, "NewPw-1234"))

        # 认证接口的访问日志不记验证码（异步写入，稍等）
        sql = (f"SELECT request_url, request_params FROM infra_api_access_log WHERE user_ip = '{ip}' "
               "AND request_url IN ('/admin-api/system/auth/sms-login', '/admin-api/system/auth/reset-password');")
        rows = []
        for _ in range(50):
            rows = run_sql(sql)
            if len(rows) >= 5:
                break
            time.sleep(0.1)
        self.assertEqual(len(rows), 5, rows)
        for _, request_params in rows:
            self.assertIn("mobile", request_params)
            for secret in (code, wrong, reset_code):
                self.assertNotIn(secret, request_params)


if __name__ == "__main__":
    unittest.main()
