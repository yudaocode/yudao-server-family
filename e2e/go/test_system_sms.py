"""System 短信的 HTTP E2E（主实例）：渠道与模板的增删改查与校验、测试发送与日志、四个免登录回调、发送验证码、短信登录与
找回密码。

不访问任何云厂商：发送前关闭渠道（日志 IGNORE、不发送），或在建好模板后把渠道配置改成不合法，后台建不出客户端时
日志停在 INIT（同 Java，异常在 try 之外）；渠道客户端的请求与签名由 internal/system/sms 的单元测试对照 Java。
验证码用例在测试期间关闭种子模板 admin-sms-login 所在的渠道（结束后恢复），验证码从本轮库里读；每个用例用自己的
X-Forwarded-For，IP 额度互不影响。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8）：
- SmsChannelServiceImpl（删除前校验没有模板；批量删除不校验存在）、SmsTemplateServiceImpl（校验渠道存在且开启 →
  编码唯一 → 渠道侧模板，华为云模板编号须为「编号 发送方」；参数名按 `\\{(.*?)}` 解析）
- SmsSendServiceImpl（模板 → 渠道 → 手机号 → 参数；模板或渠道关闭时只记 IGNORE 日志）、SmsLogServiceImpl
  （回调有日志编号时按编号更新，否则按流水号）、各渠道客户端的回调解析
- SmsCodeServiceImpl、SmsCodeRedisDAO（发送间隔按手机号 + 场景、当日条数、IP 每日与每小时额度、错误次数）、
  AdminAuthServiceImpl#sendSmsCode、smsLogin、resetPassword
"""

import datetime
import http.client
import json
import secrets
import time
import unittest
import urllib.parse
import zoneinfo

import threading

from e2e_support import (captcha_enabled, create_tenant, env, is_postgres, redis_get, request, root_admin, run_sql,
                          sql_string, wait_blocked_update)
from test_auth_login import UNAUTHORIZED, login, tenant_headers
from test_infra_apilog import wait_rows
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, HeldSession, api, error, granted_user, invalid, login_token, ok, tag

CHANNEL_NOT_EXISTS = error(1_002_011_000, "短信渠道不存在")
CHANNEL_DISABLE = error(1_002_011_001, "短信渠道不处于开启状态，不允许选择")
CHANNEL_HAS_CHILDREN = error(1_002_011_002, "无法删除，该短信渠道还有短信模板")
TEMPLATE_NOT_EXISTS = error(1_002_012_000, "短信模板不存在")
SEND_MOBILE_NOT_EXISTS = error(1_002_013_000, "手机号不存在")
SEND_TEMPLATE_NOT_EXISTS = error(1_002_013_002, "短信模板不存在")
CODE_NOT_FOUND = error(1_002_014_000, "验证码不存在")
CODE_USED = error(1_002_014_002, "验证码已使用")
CODE_EXCEED_PER_DAY = error(1_002_014_004, "超过每日短信发送数量")
CODE_TOO_FAST = error(1_002_014_005, "短信发送过于频繁")
CODE_EXCEED_VALIDATE = error(1_002_014_006, "验证码错误次数过多，请重新获取")
CODE_EXCEED_IP_HOUR = error(1_002_014_008, "超过当前 IP 每小时短信发送数量")
AUTH_MOBILE_NOT_EXISTS = error(1_002_000_007, "手机号不存在")
USER_MOBILE_NOT_EXISTS = error(1_002_003_010, "该手机号尚未注册")
BODY_MISSING = error(400, "请求参数类型错误: request body 缺失")
ZONE = zoneinfo.ZoneInfo("Asia/Shanghai")  # 服务默认时区（YUDAO_TIME_ZONE）


def code_duplicate(code):
    return error(1_002_012_001, f"已经存在编码为【{code}】的短信模板")


def param_miss(key):
    return error(1_002_013_001, f"模板参数({key})缺失")


def new_mobile():
    return "139" + "".join(secrets.choice("0123456789") for _ in range(8))


def new_ip():
    return "10.%d.%d.%d" % tuple(secrets.randbelow(250) + 1 for _ in range(3))


def channel_body(code="DEBUG_DING_TALK", status=0, api_key="k", **overrides):
    return {"signature": "e2e" + tag(), "code": code, "status": status, "remark": "e2e", "apiKey": api_key,
            "apiSecret": "s", "callbackUrl": "https://example.com/cb", **overrides}


def template_body(channel_id, code=None, content="验证码{code}", status=0, api_template_id="tpl", **overrides):
    return {"type": 1, "status": status, "code": code or "e2e_" + tag(), "name": "e2e 模板", "content": content,
            "remark": "备注", "apiTemplateId": api_template_id, "channelId": channel_id, **overrides}


def create_channel(**kwargs):
    body = api("POST", "/system/sms-channel/create", channel_body(**kwargs))
    assert body["code"] == 0, body
    return body["data"]


def create_template(channel_id, **kwargs):
    body = api("POST", "/system/sms-template/create", template_body(channel_id, **kwargs))
    assert body["code"] == 0, body
    return body["data"]


def log_row(log_id, columns):
    return run_sql(f"SELECT {', '.join(columns)} FROM system_sms_log WHERE id = {log_id};")[0]


def anonymous(method, path, body=None, ip=None, tenant=True, tenant_id=None, agent=None):
    headers = tenant_headers(tenant_id) if tenant else {}
    if ip:
        headers["X-Forwarded-For"] = ip
    if agent:
        headers["User-Agent"] = agent
    return request(method, "/admin-api" + path, headers=headers, body=body)


def callback(vendor, data, content_type):
    status, _, payload = request("POST", f"/admin-api/system/sms/callback/{vendor}", raw=True,
                                 headers={"Content-Type": content_type}, data=data.encode("utf-8"))
    assert status == 200, (status, payload)
    return json.loads(payload.decode("utf-8"))


class SmsChannelTemplateTest(unittest.TestCase):
    maxDiff = None

    def test_channel_crud_validation_and_permission(self):
        self.assertEqual(api("POST", "/system/sms-channel/create", channel_body(callbackUrl="not a url")),
                         invalid("回调 URL 格式不正确"))
        self.assertEqual(api("POST", "/system/sms-channel/create", channel_body(signature=None)),
                         invalid("短信签名不能为空"))
        body = channel_body(apiSecret=None, callbackUrl=None)
        channel_id = api("POST", "/system/sms-channel/create", body)["data"]
        got = api("GET", "/system/sms-channel/get", query={"id": channel_id})["data"]
        self.assertEqual({k: v for k, v in got.items() if k != "createTime"},
                         {"id": channel_id, "signature": body["signature"], "code": "DEBUG_DING_TALK", "status": 0,
                          "remark": "e2e", "apiKey": "k", "apiSecret": None, "callbackUrl": None})
        self.assertIsInstance(got["createTime"], int)
        # 修改：id 为 null 报不存在；remark 为 null 时保留原值
        self.assertEqual(api("PUT", "/system/sms-channel/update", channel_body()), CHANNEL_NOT_EXISTS)
        update = channel_body(id=channel_id, status=1, remark=None, apiKey="k2")
        self.assertEqual(api("PUT", "/system/sms-channel/update", update), ok(True))
        got = api("GET", "/system/sms-channel/get", query={"id": channel_id})["data"]
        self.assertEqual((got["status"], got["remark"], got["apiKey"], got["signature"]),
                         (1, "e2e", "k2", update["signature"]))
        page = api("GET", "/system/sms-channel/page", query={"pageNo": 1, "pageSize": 10,
                                                             "signature": update["signature"], "status": 1})["data"]
        self.assertEqual((page["total"], page["list"][0]["id"]), (1, channel_id))
        # 精简列表含关闭的渠道，按编号升序，只要求登录
        _, _, username, password = granted_user(root_admin()["tenant_id"], [])
        token = login_token(root_admin()["tenant_id"], username, password)
        simple = api("GET", "/system/sms-channel/simple-list", token=token)["data"]
        self.assertIn({"id": channel_id, "signature": update["signature"], "code": "DEBUG_DING_TALK"}, simple)
        self.assertEqual([item["id"] for item in simple], sorted(item["id"] for item in simple))
        self.assertEqual(api("POST", "/system/sms-channel/create", channel_body(), token=token), FORBIDDEN)
        self.assertEqual(api("GET", "/system/sms-log/page", token=token, query={"pageNo": 1, "pageSize": 1}), FORBIDDEN)
        self.assertEqual(request("GET", "/admin-api/system/sms-channel/simple-list", headers=tenant_headers()),
                         UNAUTHORIZED)
        self.assertEqual(api("DELETE", "/system/sms-channel/delete", query={"id": channel_id}), ok(True))
        self.assertEqual(api("GET", "/system/sms-channel/get", query={"id": channel_id}), ok(None))
        self.assertEqual(api("DELETE", "/system/sms-channel/delete", query={"id": channel_id}), CHANNEL_NOT_EXISTS)
        # 批量删除不校验存在，空集合不报错
        self.assertEqual(api("DELETE", "/system/sms-channel/delete-list", query={"ids": f"{channel_id},999999999"}),
                         ok(True))
        self.assertEqual(api("DELETE", "/system/sms-channel/delete-list", query={"ids": ""}), ok(True))

    def test_template_validation_crud_and_channel_children(self):
        ding = create_channel()
        huawei = create_channel(code="HUAWEI", api_key="ak sender")
        closed = create_channel(status=1)
        self.assertEqual(api("POST", "/system/sms-template/create", template_body(closed)), CHANNEL_DISABLE)
        self.assertEqual(api("POST", "/system/sms-template/create", template_body(999999999)), CHANNEL_NOT_EXISTS)
        self.assertEqual(api("POST", "/system/sms-template/create", template_body(ding, content=None)),
                         invalid("模板内容不能为空"))
        # 华为云的渠道侧模板查询不联网：编号须为「模板编号 发送方」
        self.assertEqual(api("POST", "/system/sms-template/create", template_body(huawei, api_template_id="tpl")),
                         error(1_002_012_002, "短信 API 模板调用失败，原因是：IllegalArgumentException: "
                                              "格式不正确，需要满足：apiTemplateId sender"))
        create_template(huawei, api_template_id="tpl sender")
        code = "e2e_" + tag()
        template_id = create_template(ding, code=code, content="验证码{code}，{name}{code}{}")
        got = api("GET", "/system/sms-template/get", query={"id": template_id})["data"]
        self.assertEqual((got["params"], got["channelId"], got["channelCode"], got["remark"]),
                         (["code", "name", "code", ""], ding, "DEBUG_DING_TALK", "备注"))
        self.assertEqual(api("POST", "/system/sms-template/create", template_body(ding, code=code)), code_duplicate(code))
        self.assertEqual(api("PUT", "/system/sms-template/update", template_body(ding)), TEMPLATE_NOT_EXISTS)
        update = template_body(huawei, code=code, content="{a}", status=1, api_template_id="x y", id=template_id,
                               remark=None)
        self.assertEqual(api("PUT", "/system/sms-template/update", update), ok(True))
        got = api("GET", "/system/sms-template/get", query={"id": template_id})["data"]
        self.assertEqual((got["params"], got["channelCode"], got["status"], got["remark"]),
                         (["a"], "HUAWEI", 1, "备注"))
        page = api("GET", "/system/sms-template/page", query={"pageNo": 1, "pageSize": 10, "code": code})["data"]
        self.assertEqual([item["id"] for item in page["list"]], [template_id])
        simple = api("GET", "/system/sms-template/simple-list")["data"]
        self.assertNotIn(template_id, [item["id"] for item in simple])  # 只含开启的模板
        # 渠道还有模板时不能删除（单删先校验存在）
        self.assertEqual(api("DELETE", "/system/sms-channel/delete", query={"id": huawei}), CHANNEL_HAS_CHILDREN)
        self.assertEqual(api("DELETE", "/system/sms-channel/delete-list", query={"ids": f"{closed},{huawei}"}),
                         CHANNEL_HAS_CHILDREN)
        self.assertEqual(api("GET", "/system/sms-channel/get", query={"id": closed})["data"]["id"], closed)
        self.assertEqual(api("DELETE", "/system/sms-template/delete", query={"id": template_id}), ok(True))
        self.assertEqual(api("DELETE", "/system/sms-template/delete", query={"id": template_id}), TEMPLATE_NOT_EXISTS)
        rows = run_sql(f"SELECT id FROM system_sms_template WHERE channel_id = {huawei} AND deleted = b'0';")
        self.assertEqual(api("DELETE", "/system/sms-template/delete-list", query={"ids": rows[0][0]}), ok(True))
        self.assertEqual(api("DELETE", "/system/sms-channel/delete-list", query={"ids": f"{closed},{huawei}"}),
                         ok(True))


class SmsSendTest(unittest.TestCase):
    maxDiff = None

    def test_send_ignore_init_and_log_page(self):
        channel = create_channel(code="HUAWEI", api_key="ak sender")
        code = "e2e_" + tag()
        create_template(channel, code=code, content="你好{name}，验证码{code}", api_template_id="tpl sender")
        mobile = new_mobile()
        send = {"mobile": mobile, "templateCode": code, "templateParams": {"code": 1234, "name": "芋 道", "x": None}}
        self.assertEqual(api("POST", "/system/sms-template/send-sms", {**send, "templateCode": "nope" + tag()}),
                         SEND_TEMPLATE_NOT_EXISTS)
        self.assertEqual(api("POST", "/system/sms-template/send-sms", {**send, "mobile": ""}), SEND_MOBILE_NOT_EXISTS)
        self.assertEqual(api("POST", "/system/sms-template/send-sms", {**send, "templateParams": {"code": 1}}),
                         param_miss("name"))
        self.assertEqual(api("POST", "/system/sms-template/send-sms", {**send, "templateParams": None}), SYSTEM_ERROR)
        # 渠道关闭：只记 IGNORE 日志
        run_sql(f"UPDATE system_sms_channel SET status = 1 WHERE id = {channel};")
        ignored = api("POST", "/system/sms-template/send-sms", send)["data"]
        got = api("GET", "/system/sms-log/get", query={"id": ignored})["data"]
        self.assertEqual({k: got[k] for k in ("channelId", "channelCode", "templateCode", "templateType",
                                               "templateContent", "templateParams", "apiTemplateId", "mobile",
                                               "userId", "userType", "sendStatus", "sendTime", "receiveStatus")},
                         {"channelId": channel, "channelCode": "HUAWEI", "templateCode": code, "templateType": 1,
                          "templateContent": "你好芋 道，验证码1234",
                          "templateParams": {"code": 1234, "name": "芋 道", "x": None}, "apiTemplateId": "tpl sender",
                          "mobile": mobile, "userId": None, "userType": 2, "sendStatus": 30, "sendTime": None,
                          "receiveStatus": 0})
        # 渠道开启、配置不合法：后台建不出客户端，日志停在 INIT（不联网）
        run_sql(f"UPDATE system_sms_channel SET status = 0, api_key = 'nospace' WHERE id = {channel};")
        pending = api("POST", "/system/sms-template/send-sms", send)["data"]
        time.sleep(1)
        self.assertEqual(log_row(pending, ["send_status", "send_time IS NULL", "api_send_code IS NULL"]),
                         ["0", "1", "1"])
        page = api("GET", "/system/sms-log/page", query={"pageNo": 1, "pageSize": 10, "mobile": mobile})["data"]
        self.assertEqual([item["id"] for item in page["list"]], [pending, ignored])
        page = api("GET", "/system/sms-log/page", query={"pageNo": 1, "pageSize": 10, "mobile": mobile,
                                                         "sendStatus": 30})["data"]
        self.assertEqual([item["id"] for item in page["list"]], [ignored])


class SmsCallbackTest(unittest.TestCase):
    maxDiff = None

    def ignored_logs(self, *channel_codes):
        """每个渠道编码一条 IGNORE 日志。模板建在调试渠道上（阿里云、腾讯云、七牛云建模板要访问渠道），日志的渠道编码
        再改成回调的渠道：回调只更新该渠道发出的日志。"""
        code = "e2e_" + tag()
        create_template(create_channel(), code=code, status=1)  # 模板关闭：只记 IGNORE 日志
        ids = []
        for channel_code in channel_codes:
            log_id = api("POST", "/system/sms-template/send-sms",
                         {"mobile": new_mobile(), "templateCode": code, "templateParams": {"code": 1}})["data"]
            run_sql(f"UPDATE system_sms_log SET channel_code = {sql_string(channel_code)} WHERE id = {log_id};")
            ids.append(log_id)
        return ids

    def receive(self, log_id):
        return log_row(log_id, ["receive_status", "receive_time", "api_receive_code", "api_receive_msg"])

    def test_four_vendors_anonymous_and_bad_bodies(self):
        aliyun, tencent, huawei, qiniu = self.ignored_logs("ALIYUN", "TENCENT", "HUAWEI", "QINIU")
        body = ('[{"success":"true","err_code":"DELIVERED","err_msg":"用户接收成功","phone_number":"1",'
                f'"report_time":"2026-12-05 10:00:00","biz_id":"b1","out_id":"{aliyun}"}}]')
        self.assertEqual(callback("aliyun", body, "application/json"), ok(True))
        self.assertEqual(self.receive(aliyun), ["10", "2026-12-05 10:00:00", "DELIVERED", "用户接收成功"])
        # 腾讯云没有日志编号：按流水号找日志
        sid = "sid-" + tag()
        run_sql(f"UPDATE system_sms_log SET api_serial_no = {sql_string(sid)} WHERE id = {tencent};")
        body = ('[{"report_status":"FAIL","errmsg":"E1","description":"失败","mobile":"1",'
                f'"user_receive_time":"2026-12-05 11:00:00","sid":"{sid}"}}]')
        self.assertEqual(callback("tencent", body, "application/json"), ok(True))
        self.assertEqual(self.receive(tencent), ["20", "2026-12-05 11:00:00", "E1", "失败"])
        # 华为云：表单；updateTime 按 UTC 取墙上时间
        form = urllib.parse.urlencode({"smsMsgId": "m1", "status": "DELIVRD", "statusDesc": "成功", "to": "1",
                                       "updateTime": "2026-12-05T02:00:00Z", "extend": str(huawei)})
        self.assertEqual(callback("huawei", form, "application/x-www-form-urlencoded"), ok(True))
        self.assertEqual(self.receive(huawei), ["10", "2026-12-05 02:00:00", "DELIVRD", "成功"])
        # 七牛云：delivrd_at 为秒级时间戳，按服务时区；只有 status 写进 api_receive_msg
        body = f'{{"items":[{{"status":"DELIVRD","mobile":"1","delivrd_at":1764907506,"message_id":"q","seq":"{qiniu}"}}]}}'
        self.assertEqual(callback("qiniu", body, "application/json"), ok(True))
        expected = datetime.datetime.fromtimestamp(1764907506, ZONE).strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(self.receive(qiniu), ["10", expected, "NULL", "DELIVRD"])
        # 流水号对不上、报文为空数组：不更新，照常成功
        self.assertEqual(callback("tencent", '[{"report_status":"SUCCESS","sid":"none-' + tag() + '"}]',
                                  "application/json"), ok(True))
        self.assertEqual(callback("aliyun", "[]", "application/json"), ok(True))
        # 华为云、七牛云 @RequestBody String：空请求体 400；阿里云、腾讯云解析空串失败为系统异常
        self.assertEqual(callback("huawei", "", "application/x-www-form-urlencoded"), BODY_MISSING)
        self.assertEqual(callback("qiniu", "", "application/json"), BODY_MISSING)
        self.assertEqual(callback("aliyun", "", "application/json"), SYSTEM_ERROR)
        # 表单 POST：参数先被读走，getBody 读到空串（阿里云解析失败）；@RequestBody 读到按参数表重拼的请求体
        self.assertEqual(callback("aliyun", "[]", "application/x-www-form-urlencoded"), SYSTEM_ERROR)
        self.assertEqual(callback("qiniu", '{"items":[]}', "application/x-www-form-urlencoded"), SYSTEM_ERROR)
        self.assertEqual(callback("tencent", "{}", "application/json"), SYSTEM_ERROR)

    def test_receipt_only_updates_logs_of_the_same_channel(self):
        """Java 只按日志编号或流水号更新，一个渠道的回调可以改写其它渠道的日志；Go 限定日志的渠道编码。"""
        tencent_log, aliyun_log = self.ignored_logs("TENCENT", "ALIYUN")
        unchanged = ["0", "NULL", "NULL", "NULL"]
        body = (f'[{{"success":"true","err_code":"DELIVERED","err_msg":"ok","report_time":"2026-12-05 10:00:00",'
                f'"biz_id":"b","out_id":"{tencent_log}"}}]')
        self.assertEqual(callback("aliyun", body, "application/json"), ok(True))
        self.assertEqual(self.receive(tencent_log), unchanged)
        form = urllib.parse.urlencode({"smsMsgId": "m", "status": "DELIVRD", "statusDesc": "成功",
                                       "updateTime": "2026-12-05T02:00:00Z", "extend": str(tencent_log)})
        self.assertEqual(callback("huawei", form, "application/x-www-form-urlencoded"), ok(True))
        self.assertEqual(self.receive(tencent_log), unchanged)
        # 流水号属于阿里云的日志：腾讯云回调找不到
        sid = "sid-" + tag()
        run_sql(f"UPDATE system_sms_log SET api_serial_no = {sql_string(sid)} WHERE id = {aliyun_log};")
        body = f'[{{"report_status":"SUCCESS","user_receive_time":"2026-12-05 11:00:00","sid":"{sid}"}}]'
        self.assertEqual(callback("tencent", body, "application/json"), ok(True))
        self.assertEqual(self.receive(aliyun_log), unchanged)
        # 同一渠道照常更新
        body = (f'[{{"success":"true","err_code":"DELIVERED","err_msg":"ok","report_time":"2026-12-05 10:00:00",'
                f'"biz_id":"b","out_id":"{aliyun_log}"}}]')
        self.assertEqual(callback("aliyun", body, "application/json"), ok(True))
        self.assertEqual(self.receive(aliyun_log), ["10", "2026-12-05 10:00:00", "DELIVERED", "ok"])


class SmsCodeTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        # 关闭验证码模板所在的渠道：发送只记 IGNORE，不访问钉钉
        cls.channels = run_sql("SELECT DISTINCT c.id, c.status FROM system_sms_channel c JOIN system_sms_template t "
                               "ON t.channel_id = c.id WHERE t.code IN ('admin-sms-login', 'admin-reset-password');")
        ids = ",".join(row[0] for row in cls.channels)
        run_sql(f"UPDATE system_sms_channel SET status = 1 WHERE id IN ({ids});")

    @classmethod
    def tearDownClass(cls):
        for channel_id, status in cls.channels:
            run_sql(f"UPDATE system_sms_channel SET status = {status} WHERE id = {channel_id};")

    def user_with_mobile(self, tenant=None, mobile=None):
        tenant = tenant or root_admin()["tenant_id"]
        _, _, username, password = granted_user(tenant, [])
        mobile = mobile or new_mobile()
        run_sql(f"UPDATE system_users SET mobile = '{mobile}' WHERE username = {sql_string(username)};")
        return username, password, mobile

    def last_code(self, mobile, scene):
        return run_sql(f"SELECT id, code, today_index, used, create_ip, tenant_id FROM system_sms_code "
                       f"WHERE mobile = '{mobile}' AND scene = {scene} ORDER BY id DESC LIMIT 1;")[0]

    def insert_code(self, mobile, scene, code, minutes_ago=0, today_index=1, tenant=None):
        """直接写一条验证码；tenant 默认根租户（Go 只认签发租户一致的验证码），传 0 模拟 Java 写入的旧行。"""
        tenant = root_admin()["tenant_id"] if tenant is None else tenant
        created = (datetime.datetime.now(ZONE) - datetime.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")
        return run_sql("INSERT INTO system_sms_code (mobile, code, create_ip, scene, today_index, used, create_time, "
                       f"update_time, tenant_id) VALUES ('{mobile}', '{code}', '1.1.1.1', {scene}, {today_index}, 0, "
                       f"'{created}', '{created}', {tenant}); SELECT LAST_INSERT_ID();")[-1][0]

    def test_send_and_sms_login(self):
        username, _, mobile = self.user_with_mobile()
        ip = new_ip()
        send = {"mobile": mobile, "scene": 21}
        self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {**send, "mobile": new_mobile()}, ip),
                         AUTH_MOBILE_NOT_EXISTS)
        self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {**send, "mobile": "123"}, ip),
                         invalid("手机号格式不正确"))
        self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {**send, "scene": 99}, ip),
                         invalid("必须在指定范围 [1, 2, 3, 4, 5, 21, 22, 23]"))
        self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", send, ip), ok(True))
        code_id, code, today_index, used, create_ip, tenant_id = self.last_code(mobile, 21)
        self.assertRegex(code, r"^\d{6}$")
        # 验证码绑定签发租户（Java @TenantIgnore，此列恒为 0）
        self.assertEqual((today_index, used, create_ip, tenant_id), ("1", "0", ip, str(root_admin()["tenant_id"])))
        # 短信日志遮蔽验证码（Java 原样记录），管理端读出同样遮蔽
        log_id, *log = run_sql("SELECT id, template_code, send_status, template_content, template_params, user_id, "
                               f"user_type FROM system_sms_log WHERE mobile = '{mobile}' ORDER BY id DESC LIMIT 1;")[0]
        self.assertEqual(log, ["admin-sms-login", "30", "您的验证码是******", '{"code":"******"}', "NULL", "NULL"])
        got = api("GET", "/system/sms-log/get", query={"id": log_id})["data"]
        self.assertEqual((got["templateContent"], got["templateParams"]), ("您的验证码是******", {"code": "******"}))
        # 库里已有的明文（Java 或旧版写入）读出时遮蔽；非验证码模板见 SmsSendTest，原样返回
        run_sql(f"UPDATE system_sms_log SET template_content = '您的验证码是{code}', "
                f"template_params = '{{\"code\":\"{code}\"}}' WHERE id = {log_id};")
        page = api("GET", "/system/sms-log/page", query={"pageNo": 1, "pageSize": 10, "mobile": mobile})["data"]
        item = next(item for item in page["list"] if str(item["id"]) == log_id)
        self.assertEqual((item["templateContent"], item["templateParams"]), ("您的验证码是******", {"code": "******"}))
        self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", send, ip), CODE_TOO_FAST)
        # 其它场景不受登录场景的发送间隔限制；先写验证码再找模板，种子没有 admin-sms-register 模板，记录照样留下
        self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {**send, "scene": 22}, ip),
                         SEND_TEMPLATE_NOT_EXISTS)
        self.assertEqual(self.last_code(mobile, 22)[2:5], ["2", "0", ip])
        login_body = {"mobile": mobile, "code": "000000" if code != "000000" else "111111"}
        self.assertEqual(anonymous("POST", "/system/auth/sms-login", login_body, ip), CODE_NOT_FOUND)
        self.assertEqual(anonymous("POST", "/system/auth/sms-login", {"mobile": mobile, "code": ""}, ip),
                         invalid("验证码不能为空"))
        agent = "e2e-sms-login-" + tag()
        result = anonymous("POST", "/system/auth/sms-login", {"mobile": mobile, "code": code}, ip, agent=agent)
        self.assertEqual(result["code"], 0, result)
        self.assertTrue(result["data"]["accessToken"])
        # API 访问日志不记验证码，手机号照记
        params = json.loads(wait_rows("infra_api_access_log", ["request_params"], f"user_agent = {sql_string(agent)}")
                            [0]["request_params"])
        self.assertEqual(json.loads(params["body"]), {"mobile": mobile})
        tenant = root_admin()["tenant_id"]
        self.assertEqual(run_sql(f"SELECT log_type, result, user_ip FROM system_login_log WHERE tenant_id = {tenant} "
                                 f"AND username = '{mobile}' ORDER BY id DESC LIMIT 1;"), [["103", "0", ip]])
        self.assertEqual(run_sql(f"SELECT used, used_ip, used_time IS NOT NULL FROM system_sms_code WHERE id = {code_id};"),
                         [["1", ip, "1"]])
        self.assertEqual(anonymous("POST", "/system/auth/sms-login", {"mobile": mobile, "code": code}, ip), CODE_USED)
        user_id = run_sql(f"SELECT id FROM system_users WHERE username = {sql_string(username)};")[0][0]
        self.assertEqual(run_sql(f"SELECT user_id FROM system_login_log WHERE username = '{mobile}' "
                                 "ORDER BY id DESC LIMIT 1;"), [[user_id]])

    def test_reset_password_and_validate_limit(self):
        username, old_password, mobile = self.user_with_mobile()
        ip = new_ip()
        if captcha_enabled():
            self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 23}, ip),
                             invalid("验证码不能为空"))
        else:
            self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 23}, ip),
                             ok(True))
        reset = {"mobile": mobile, "code": "246810", "password": "newpass1"}
        self.assertEqual(anonymous("POST", "/system/auth/reset-password", {**reset, "password": "abc"}, ip),
                         invalid("密码长度为 4-16 位"))
        self.assertEqual(anonymous("POST", "/system/auth/reset-password", {**reset, "mobile": new_mobile()}, ip),
                         USER_MOBILE_NOT_EXISTS)
        # 错 5 次后，即使验证码正确也拒绝
        self.insert_code(mobile, 23, "246810")
        for _ in range(5):
            self.assertEqual(anonymous("POST", "/system/auth/reset-password", {**reset, "code": "135790"}, ip),
                             CODE_NOT_FOUND)
        self.assertEqual(anonymous("POST", "/system/auth/reset-password", reset, ip), CODE_EXCEED_VALIDATE)
        # 新的验证码重新计数
        code_id = self.insert_code(mobile, 23, "246810")
        self.assertEqual(anonymous("POST", "/system/auth/reset-password", reset, ip), ok(True))
        self.assertEqual(run_sql(f"SELECT used FROM system_sms_code WHERE id = {code_id};"), [["1"]])
        tenant = root_admin()["tenant_id"]
        self.assertEqual(login(username, old_password, headers=tenant_headers(tenant))["code"], 1_002_000_000)
        self.assertEqual(login(username, "newpass1", headers=tenant_headers(tenant))["code"], 0)
        # 匿名请求不写「重置用户密码」操作日志（Java 写入时 user_id 为 null 而失败）
        user_id = run_sql(f"SELECT id FROM system_users WHERE username = {sql_string(username)};")[0][0]
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_operate_log WHERE biz_id = {user_id};"), [["0"]])
        self.assertEqual(anonymous("POST", "/system/auth/reset-password", reset, ip), CODE_USED)

    def test_daily_and_ip_hour_limits(self):
        _, _, mobile = self.user_with_mobile()
        now = datetime.datetime.now(ZONE)
        if now.hour == 0 and now.minute < 5 or now.minute >= 58:
            self.skipTest("临近整点或零点，日与小时的计数可能跨界")
        self.insert_code(mobile, 21, "111111", minutes_ago=2, today_index=10)
        self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 21}, new_ip()),
                         CODE_EXCEED_PER_DAY)
        ip = new_ip()
        mobiles = [self.user_with_mobile()[2] for _ in range(11)]
        for item in mobiles[:10]:
            self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {"mobile": item, "scene": 21}, ip),
                             ok(True))
        self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobiles[10], "scene": 21}, ip),
                         CODE_EXCEED_IP_HOUR)
        # 小时额度不足时归还已占用的当日额度
        self.assertEqual(redis_get(f"sms_code_send_ip_count:{now.strftime('%Y%m%d')}:{ip}"), "10")
        self.assertEqual(redis_get(f"sms_code_send_ip_hour_count:{now.strftime('%Y%m%d%H')}:{ip}"), "10")


    def test_code_is_bound_to_issuing_tenant(self):
        """Java SmsCodeDO 为 @TenantIgnore：A 租户收到的验证码可在 B 租户登录、找回密码。Go 绑定签发租户：别的租户报
        不存在、不占错误次数、不认领；租户为 0 的旧行都不通过；发送间隔仍按手机号跨租户计算。"""
        tenant_a, tenant_b = root_admin()["tenant_id"], create_tenant("e2e-sms-b-" + tag())
        mobile, ip = new_mobile(), new_ip()
        username_a, _, _ = self.user_with_mobile(mobile=mobile)
        username_b, _, _ = self.user_with_mobile(tenant=tenant_b, mobile=mobile)
        self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 21}, ip), ok(True))
        code_id, code, *_ = self.last_code(mobile, 21)
        login_body = {"mobile": mobile, "code": code}
        for _ in range(6):  # 超过错误次数上限也不影响 A
            self.assertEqual(anonymous("POST", "/system/auth/sms-login", login_body, ip, tenant_id=tenant_b),
                             CODE_NOT_FOUND)
        self.assertIsNone(redis_get(f"sms_code_validate_count:{code_id}"))
        self.assertEqual(run_sql(f"SELECT used FROM system_sms_code WHERE id = {code_id};"), [["0"]])
        # 发送间隔跨租户：A 刚发过，B 立即发送过快
        self.assertEqual(anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 21}, ip,
                                   tenant_id=tenant_b), CODE_TOO_FAST)
        result = anonymous("POST", "/system/auth/sms-login", login_body, ip)
        self.assertEqual(result["code"], 0, result)
        # 找回密码：B 签发的验证码 A 不能用
        self.insert_code(mobile, 23, "246810", tenant=tenant_b)
        reset = {"mobile": mobile, "code": "246810", "password": "newpass1"}
        self.assertEqual(anonymous("POST", "/system/auth/reset-password", reset, ip), CODE_NOT_FOUND)
        self.assertEqual(anonymous("POST", "/system/auth/reset-password", reset, ip, tenant_id=tenant_b), ok(True))
        self.assertEqual(login(username_b, "newpass1", headers=tenant_headers(tenant_b))["code"], 0)
        self.assertEqual(login(username_a, "newpass1", headers=tenant_headers(tenant_a))["code"], 1_002_000_000)
        # 租户为 0 的旧行（Java 写入）在任何租户都不通过
        self.insert_code(mobile, 21, "135791", tenant=0)
        for tenant in (tenant_a, tenant_b):
            self.assertEqual(anonymous("POST", "/system/auth/sms-login", {"mobile": mobile, "code": "135791"}, ip,
                                       tenant_id=tenant), CODE_NOT_FOUND)

    def test_concurrent_send_for_same_mobile(self):
        """同一手机号并发签发：Java 先查最新一条再插入，并发时都通过；Go 串行，只有一个成功，其余发送过快。"""
        _, _, mobile = self.user_with_mobile()
        results = []
        barrier = threading.Barrier(6)

        def send():
            barrier.wait()
            results.append(anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 21}, new_ip()))

        threads = [threading.Thread(target=send) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(result["code"] for result in results), [0] + [CODE_TOO_FAST["code"]] * 5, results)
        self.assertEqual(run_sql(f"SELECT COUNT(*), MAX(today_index) FROM system_sms_code WHERE mobile = '{mobile}';"),
                         [["1", "1"]])

    def test_send_serialized_while_insert_is_slow(self):
        """签发写库很慢（另一个会话挡住 system_sms_code 的插入 13 秒）时，同一手机号的第二个签发仍报发送过快：
        修订前的 10 秒 Redis 租约在写库期间过期，第二个签发查不到第一条、等挡锁结束后两条都写入。"""
        _, _, mobile = self.user_with_mobile()
        if is_postgres():
            blocker = HeldSession("BEGIN; LOCK TABLE system_sms_code IN SHARE MODE; DO SLEEP(13); COMMIT;")
        else:
            blocker = HeldSession("LOCK TABLES system_sms_code READ; DO SLEEP(13); UNLOCK TABLES;")
        self.assertTrue(blocker.wait_locked())
        first = []
        sender = threading.Thread(target=lambda: first.append(
            anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 21}, new_ip())))
        sender.start()
        wait_blocked_update("system_sms_code", statement="INSERT INTO")
        # 第一个签发已等了 10.5 秒以上（用例请求的超时为 15 秒，挡锁 13 秒）
        time.sleep(10.5)
        second = anonymous("POST", "/system/auth/send-sms-code", {"mobile": mobile, "scene": 21}, new_ip())
        blocker.join()
        sender.join(30)
        self.assertFalse(sender.is_alive())
        self.assertEqual(first, [ok(True)])
        self.assertEqual(second, CODE_TOO_FAST)
        self.assertEqual(run_sql(f"SELECT COUNT(*), MAX(today_index) FROM system_sms_code WHERE mobile = '{mobile}';"),
                         [["1", "1"]])
        self.assertEqual(run_sql(f"SELECT COUNT(*) FROM system_sms_log WHERE mobile = '{mobile}';"), [["1"]])

    def disconnected_send(self, mobile, blocker, table, statement):
        """另一个会话（blocker）挡住 table 时发出签发请求，观察到它的 statement 在等锁后关闭连接（客户端结束，服务端
        读到连接关闭即取消请求的 ctx），再等 1 秒。返回时 blocker 仍持锁、到它自己的 SLEEP 结束才放行：调用方用
        blocker.join() 等它；用例中途失败时由 addCleanup 等它结束，锁不会留给后面的用例。"""
        self.addCleanup(blocker.join)
        self.assertTrue(blocker.wait_locked())
        base = urllib.parse.urlsplit(env("E2E_BASE_URL"))
        connection = http.client.HTTPConnection(base.hostname, base.port, timeout=30)
        try:
            connection.request("POST", "/admin-api/system/auth/send-sms-code",
                               body=json.dumps({"mobile": mobile, "scene": 21}),
                               headers={**tenant_headers(), "X-Forwarded-For": new_ip(),
                                        "Content-Type": "application/json"})
            wait_blocked_update(table, statement=statement)
        finally:
            connection.close()
        time.sleep(1)

    def canceled_error_logs(self, mobile):
        """该手机号签发请求的 API 错误日志（取消按系统异常写入）的 exception_message。"""
        rows = wait_rows("infra_api_error_log", ["exception_message"],
                         "request_url = '/admin-api/system/auth/send-sms-code' "
                         f"AND request_params LIKE '%{mobile}%'")
        return [row["exception_message"] for row in rows]

    def counts(self, mobile):
        return (run_sql(f"SELECT COUNT(*) FROM system_sms_code WHERE mobile = '{mobile}';")[-1][0],
                run_sql(f"SELECT COUNT(*) FROM system_sms_log WHERE mobile = '{mobile}';")[-1][0])

    def test_disconnect_after_commit_still_sends_once(self):
        """签发事务已提交、发送准备（查模板）被挡住时客户端断开：验证码已在库里，放行后仍查模板、写发送日志一次。
        修订前（e88ea48）发送准备用请求的 ctx，断开即取消查询，验证码留下而短信日志为 0。请求按取消结束时的错误
        日志写明验证码已提交、短信在后台继续（修订前只有 context canceled，看不出已提交）。"""
        _, _, mobile = self.user_with_mobile()
        if is_postgres():
            blocker = HeldSession("BEGIN; LOCK TABLE system_sms_template IN ACCESS EXCLUSIVE MODE; DO SLEEP(10); "
                                  "COMMIT;")
        else:
            blocker = HeldSession("LOCK TABLES system_sms_template WRITE; DO SLEEP(10); UNLOCK TABLES;")
        self.disconnected_send(mobile, blocker, "system_sms_template", "SELECT * FROM")
        self.assertEqual(self.counts(mobile), ("1", "0"), "断开时验证码已提交、发送日志尚未写入")
        blocker.join()
        rows = wait_rows("system_sms_log", ["template_code", "send_status"], f"mobile = '{mobile}'")
        self.assertEqual(rows, [{"template_code": "admin-sms-login", "send_status": "30"}])
        time.sleep(1)
        self.assertEqual(self.counts(mobile), ("1", "1"), "只发送一次")
        messages = self.canceled_error_logs(mobile)
        self.assertEqual(len(messages), 1, messages)
        self.assertIn("验证码已提交，请求已取消，短信在后台继续发送: context canceled", messages[0])

    def test_disconnect_before_commit_sends_nothing(self):
        """签发写库被挡住（尚未提交）时客户端断开：事务回滚，不留验证码、不发送。"""
        _, _, mobile = self.user_with_mobile()
        if is_postgres():
            blocker = HeldSession("BEGIN; LOCK TABLE system_sms_code IN SHARE MODE; DO SLEEP(10); COMMIT;")
        else:
            blocker = HeldSession("LOCK TABLES system_sms_code READ; DO SLEEP(10); UNLOCK TABLES;")
        self.disconnected_send(mobile, blocker, "system_sms_code", "INSERT INTO")
        blocker.join()
        time.sleep(2)
        self.assertEqual(self.counts(mobile), ("0", "0"))
        messages = self.canceled_error_logs(mobile)
        self.assertEqual(len(messages), 1, messages)
        self.assertNotIn("验证码已提交", messages[0], "提交前取消已回滚，不应写成已提交")


if __name__ == "__main__":
    unittest.main()
