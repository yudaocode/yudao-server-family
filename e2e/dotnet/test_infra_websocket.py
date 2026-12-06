"""（自 e2e/go/test_infra_websocket.py 移植，断言不变。）

Infra WebSocket 与通知公告推送的 HTTP/WebSocket E2E：/infra/ws 的握手、ping/pong、演示消息的单发与群发、
clientId 替换、二进制消息关闭，以及 /system/notice/push 经 WebSocket 推送给本租户的管理员。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8，摘要见 output/go/ws-sse-contract.md）：
- WebSocketAuthorizeRequestsCustomizer（/infra/ws 按路径放行、不限方法）、LoginUserHandshakeInterceptor（没有登录用户时
  不升级：拦截器返回 false，响应 200、无响应体）、Spring 6.2.19 AbstractHandshakeHandler#doHandshake（方法 405 与 Allow、
  Upgrade 与 Connection 的 400 文案、版本 426）；Allow 的两个方法在 Java 里顺序不定（Set.of），这里断言 .NET 的固定顺序
- WebSocketSessionHandlerDecorator（同用户同 clientId 同租户替换旧连接，4001 REPLACED）、JsonWebSocketMessageHandler
  （ping 回 pong；解析失败、无监听只记日志）、TextWebSocketHandler（二进制消息 1003 Binary messages not supported）
- DemoWebSocketMessageListener（toUserId 单发、空串按 null 群发，限定发送者租户）、AbstractWebSocketMessageSender（信封
  {type, content}，content 是 JSON 文本；按消息租户过滤）
- NoticeController#push（先查公告、不存在按系统异常；transport 默认 WEBSOCKET、区分大小写；SSE 关闭时不发送仍返回 true）；
  推送内容是 NoticeDO 经 Jackson 的属性顺序（output/go/notice-json-probe 实跑）
"""

import json
import unittest
import urllib.parse

from e2e_support import create_admin, create_tenant, root_admin
from test_auth_login import login, tenant_headers
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, api, error, granted_user, login_token, ok, tag
from ws_support import OP_BINARY, Client, Closed, HandshakeRejected, raw_http

UPGRADE = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
           "Sec-WebSocket-Version": "13"}


def tokens(tenant_id, username, password):
    body = login(username, password, headers=tenant_headers(tenant_id))
    assert body["code"] == 0, body
    return body["data"]["accessToken"], body["data"]["refreshToken"]


def connect(token, **query):
    return Client("/infra/ws?" + urllib.parse.urlencode({"token": token, **query}))


def new_admin(tenant_id):
    """在租户下现场创建超级管理员，返回 (用户编号, 访问令牌, 刷新令牌)。"""
    username, password = "e2ews" + tag(), "Pw" + tag()
    user_id = create_admin(tenant_id, username, password)
    access, refresh = tokens(tenant_id, username, password)
    return user_id, access, refresh


class WebSocketHandshakeTest(unittest.TestCase):

    def test_not_upgraded_without_login(self):
        # 没有令牌、令牌无效：按匿名放行到握手处理，拦截器返回 false，响应 200 且没有响应体与 Content-Type
        for path in ("/infra/ws", "/infra/ws?token=e2e-invalid"):
            for method in ("GET", "POST"):
                status, headers, body, _ = raw_http(method, path, UPGRADE)
                self.assertEqual((status, body, headers.get("content-type")), (200, b"", None), (method, path))

    def test_handshake_rejections(self):
        access, _ = tokens(root_admin()["tenant_id"], root_admin()["username"], root_admin()["password"])
        path = "/infra/ws?token=" + access
        status, headers, body, _ = raw_http("POST", path, UPGRADE)
        self.assertEqual((status, body, headers.get("allow")), (405, b"", "GET,CONNECT"))
        cases = (
            ({"Upgrade": "h2c"}, 400, b'Can "Upgrade" only to "WebSocket".', None),
            ({"Connection": "keep-alive"}, 400, b'"Connection" must be "upgrade".', None),
            ({"Sec-WebSocket-Version": "8"}, 426, b"", "13"),
        )
        for changes, expected_status, expected_body, version in cases:
            status, headers, body, _ = raw_http("GET", path, {**UPGRADE, **changes})
            self.assertEqual((status, body, headers.get("sec-websocket-version"), headers.get("content-type")),
                             (expected_status, expected_body, version, None), changes)

    def test_ping_pong_with_access_or_refresh_token(self):
        root = root_admin()
        access, refresh = tokens(root["tenant_id"], root["username"], root["password"])
        # 前端用刷新令牌连接（Java 的令牌校验接受刷新令牌）；也可以带 Authorization 请求头
        for client in (connect(refresh), Client("/infra/ws", {"Authorization": "Bearer " + access})):
            client.send("ping")
            self.assertEqual(client.recv(), "pong")
            client.close()


class WebSocketMessageTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tenant = create_tenant("e2e-ws-" + tag())
        cls.a_id, cls.a_token, _ = new_admin(cls.tenant)
        cls.b_id, cls.b_token, _ = new_admin(cls.tenant)
        other = create_tenant("e2e-ws-other-" + tag())
        cls.c_id, cls.c_token, _ = new_admin(other)

    def test_demo_single_and_broadcast(self):
        a, b, c = connect(self.a_token), connect(self.b_token), connect(self.c_token)
        # 解析失败、类型为空、没有监听：只记日志，不回包，连接保持
        for text in ("{", "null", '{"type":""}', '{"type":"none","content":"{}"}',
                     '{"type":"demo-message-send","content":{}}', '{"type":"demo-message-send"}'):
            a.send(text)
        a.send("ping")
        self.assertEqual(a.recv(), "pong")
        a.send(json.dumps({"type": "demo-message-send", "content": json.dumps({"text": "单发 <&>", "toUserId": self.b_id})}))
        expected = json.dumps({"fromUserId": self.a_id, "text": "单发 <&>", "single": True}, ensure_ascii=False,
                              separators=(",", ":"))
        self.assertEqual(b.recv(), json.dumps({"type": "demo-message-receive", "content": expected},
                                              ensure_ascii=False, separators=(",", ":")))
        a.recv_none()
        # toUserId 为空串：Jackson 按 null 处理，群发给发送者租户的全部管理员
        a.send(json.dumps({"type": "demo-message-send", "content": json.dumps({"text": "群发", "toUserId": ""})}))
        for client in (a, b):
            envelope = json.loads(client.recv())
            self.assertEqual((envelope["type"], json.loads(envelope["content"])),
                             ("demo-message-receive", {"fromUserId": self.a_id, "text": "群发", "single": False}))
        c.recv_none()
        for client in (a, b, c):
            client.close()

    def test_client_id_replaces_old_connection(self):
        first = connect(self.a_token, clientId="e2e-tab")
        other = connect(self.a_token, clientId="e2e-other")
        connect(self.a_token, clientId="e2e-tab")
        with self.assertRaises(Closed) as closed:
            first.recv()
        self.assertEqual((closed.exception.code, closed.exception.reason), (4001, "REPLACED"))
        other.send("ping")
        self.assertEqual(other.recv(), "pong")

    def test_binary_message_closes(self):
        client = connect(self.a_token)
        client.send(b"\x01", OP_BINARY)
        with self.assertRaises(Closed) as closed:
            client.recv()
        self.assertEqual((closed.exception.code, closed.exception.reason), (1003, "Binary messages not supported"))


class NoticePushTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tenant = create_tenant("e2e-push-" + tag())
        cls.a_id, cls.a_token, _ = new_admin(cls.tenant)
        cls.b_id, cls.b_token, _ = new_admin(cls.tenant)
        cls.other = create_tenant("e2e-push-other-" + tag())
        cls.c_id, cls.c_token, _ = new_admin(cls.other)

    def push(self, token=None, **query):
        return api("POST", "/system/notice/push", token=token or self.a_token, tenant_id=self.tenant, query=query)

    def create_notice(self):
        body = api("POST", "/system/notice/create", token=self.a_token, tenant_id=self.tenant,
                   body={"title": "e2e 推送 " + tag(), "type": 1, "content": "<p>内容</p>", "status": 0})
        self.assertEqual(body["code"], 0, body)
        return body["data"]

    def test_push_over_websocket(self):
        notice_id = self.create_notice()
        a, b, c = connect(self.a_token), connect(self.b_token), connect(self.c_token)
        self.assertEqual(self.push(id=notice_id), ok(True))
        notice = api("GET", "/system/notice/get", token=self.a_token, tenant_id=self.tenant, query={"id": notice_id})["data"]
        for client in (a, b):
            envelope = json.loads(client.recv())
            self.assertEqual(list(envelope), ["type", "content"])
            self.assertEqual(envelope["type"], "notice-push")
            content = json.loads(envelope["content"])
            # NoticeDO：父类 BaseDO 的字段在前
            self.assertEqual(list(content), ["createTime", "updateTime", "creator", "updater", "deleted", "id", "title",
                                             "type", "content", "status"])
            self.assertEqual({k: content[k] for k in ("createTime", "creator", "updater", "deleted", "id", "title",
                                                      "type", "content", "status")},
                             {"createTime": notice["createTime"], "creator": str(self.a_id), "updater": str(self.a_id),
                              "deleted": False, "id": notice_id, "title": notice["title"], "type": 1,
                              "content": "<p>内容</p>", "status": 0})
            self.assertIsInstance(content["updateTime"], int)
        # 另一个租户的管理员收不到
        c.recv_none()
        # transport 空串取默认值 WEBSOCKET
        self.assertEqual(self.push(id=notice_id, transport=""), ok(True))
        self.assertEqual(json.loads(a.recv())["type"], "notice-push")
        self.assertEqual(json.loads(b.recv())["type"], "notice-push")
        # SSE 关闭（yudao.sse.enable 默认 false）：不发送，仍返回 true
        self.assertEqual(self.push(id=notice_id, transport="SSE"), ok(True))
        a.recv_none()
        for client in (a, b, c):
            client.close()

    def test_push_validation(self):
        notice_id = self.create_notice()
        bad = error(400, "推送方式必须是 WEBSOCKET 或 SSE")
        self.assertEqual(self.push(id=notice_id, transport="sse"), bad)
        self.assertEqual(self.push(id=notice_id, transport=["WEBSOCKET", "WEBSOCKET"]), bad)
        # 先查公告：不存在时 Assert.notNull 按系统异常，即使推送方式不合法
        self.assertEqual(self.push(id=notice_id + 1_000_000, transport="sse"), SYSTEM_ERROR)
        self.assertEqual(self.push(), error(400, "请求参数缺失:id"))
        # 另一个租户的公告按不存在处理
        other = api("POST", "/system/notice/push", token=self.c_token, tenant_id=self.other, query={"id": notice_id})
        self.assertEqual(other, SYSTEM_ERROR)
        _, _, username, password = granted_user(self.tenant, ["system:notice:query"])
        self.assertEqual(self.push(token=login_token(self.tenant, username, password), id=notice_id), FORBIDDEN)


if __name__ == "__main__":
    unittest.main()
