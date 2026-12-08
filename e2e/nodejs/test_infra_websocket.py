"""Infra WebSocket 与通知公告推送的 HTTP/WebSocket E2E：/infra/ws 的握手、ping/pong、演示消息的单发与群发、
clientId 替换、二进制消息、非法 UTF-8 与超长文本的关闭、登出后的凭据复核，以及 /system/notice/push 经 WebSocket
推送给本租户的管理员。用例移植自 e2e/go/test_infra_websocket.py，断言以 nodejs/src/framework/websocket 为准。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8，Spring 6.2.19 / Tomcat 10.1.55）：
- WebSocketAuthorizeRequestsCustomizer（/infra/ws 按路径放行、不限方法）、LoginUserHandshakeInterceptor（没有登录用户时
  不升级：响应 200、无响应体）、AbstractHandshakeHandler#doHandshake（方法 405 与 Allow、Upgrade 与 Connection 的 400
  文案、缺少 Sec-WebSocket-Key 400、版本 426）；Allow 的两个方法在 Java 里顺序不定（Set.of），这里断言 Node 的固定顺序
- WebSocketSessionHandlerDecorator（同用户同 clientId 同租户替换旧连接，4001 REPLACED）、JsonWebSocketMessageHandler
  （ping 回 pong；解析失败、无监听只记日志）、TextWebSocketHandler（二进制消息 1003）、Tomcat 的文本消息缓冲（8192
  个字符，超出 1009；非法 UTF-8 为 1007）
- DemoWebSocketMessageListener（toUserId 单发、空串按 null 群发，限定发送者租户）、AbstractWebSocketMessageSender（信封
  {type, content}，content 是 JSON 文本；按消息租户过滤）
- NoticeController#push（先查公告；transport 默认 WEBSOCKET、区分大小写；SSE 关闭时不发送仍返回 true）

与 Go 用例的差异：
- Node 特有：按 YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL（默认 25s）周期复核会话凭据，登出后以 4401 TOKEN_INVALID 关闭
  （Go 没有这一步）；复核间隔大于 2s 时跳过，用 --server-env YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL=1s 运行
- 新增 Node 实现覆盖的情形：缺少 Sec-WebSocket-Key 的 400、非法 UTF-8 的 1007、超过 8192 个字符的 1009、
  超过 64 KB 读取上限的 1009（无原因）
- 关闭 WebSocket（YUDAO_WEBSOCKET_ENABLE=false）时这些用例跳过
- transport=SSE 的推送不论 SSE 是否开启，WebSocket 连接都收不到；SSE 开启时的推送内容在 test_infra_sse 里断言
"""

import json
import unittest

from e2e_support import create_tenant, request, root_admin
from test_auth_login import bearer
from test_system_admin import FORBIDDEN, SYSTEM_ERROR, api, error, granted_user, login_token, ok, tag
from ws_support import OP_BINARY, OP_TEXT, Client, Closed, connect, credential_check_millis, new_admin, raw_http, \
    tokens, websocket_enabled

UPGRADE = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
           "Sec-WebSocket-Version": "13"}

REASON_TEXT_TOO_BIG = ("The decoded text message was too big for the output buffer and the endpoint does not "
                       "support partial messages")
REASON_INVALID_UTF8 = ("A WebSocket text frame was received that could not be decoded to UTF-8 because it contained "
                       "invalid byte sequences")

SKIP_WS = unittest.skipUnless(websocket_enabled(), "服务关闭了 WebSocket（YUDAO_WEBSOCKET_ENABLE=false）")


@SKIP_WS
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
        no_key = {name: value for name, value in UPGRADE.items() if name != "Sec-WebSocket-Key"}
        cases = (
            (UPGRADE | {"Upgrade": "h2c"}, 400, b'Can "Upgrade" only to "WebSocket".', None),
            (UPGRADE | {"Connection": "keep-alive"}, 400, b'"Connection" must be "upgrade".', None),
            (no_key, 400, b"", None),
            (UPGRADE | {"Sec-WebSocket-Version": "8"}, 426, b"", "13"),
        )
        for request_headers, expected_status, expected_body, version in cases:
            status, headers, body, _ = raw_http("GET", path, request_headers)
            self.assertEqual((status, body, headers.get("sec-websocket-version"), headers.get("content-type")),
                             (expected_status, expected_body, version, None), request_headers)

    def test_ping_pong_with_access_or_refresh_token(self):
        root = root_admin()
        access, refresh = tokens(root["tenant_id"], root["username"], root["password"])
        # 前端用刷新令牌连接（令牌校验也接受刷新令牌）；也可以带 Authorization 请求头
        for client in (connect(refresh), Client("/infra/ws", {"Authorization": "Bearer " + access})):
            client.send("ping")
            self.assertEqual(client.recv(), "pong")
            client.close()


@SKIP_WS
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
        # 解析失败、类型为空、没有监听、内容不是字符串：只记日志，不回包，连接保持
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
        # toUserId 为空串：按 null 处理，群发给发送者租户的全部管理员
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
        replacing = connect(self.a_token, clientId="e2e-tab")
        for client in (first, other, replacing):
            self.addCleanup(client.close)
        with self.assertRaises(Closed) as closed:
            first.recv()
        self.assertEqual((closed.exception.code, closed.exception.reason), (4001, "REPLACED"))
        other.send("ping")
        self.assertEqual(other.recv(), "pong")

    def test_binary_message_closes(self):
        client = connect(self.a_token)
        self.addCleanup(client.close)
        client.send(b"\x01", OP_BINARY)
        with self.assertRaises(Closed) as closed:
            client.recv()
        self.assertEqual((closed.exception.code, closed.exception.reason), (1003, "Binary messages not supported"))

    def test_invalid_utf8_closes(self):
        client = connect(self.a_token)
        self.addCleanup(client.close)
        client.send(b"\xff\xfe", OP_TEXT)
        with self.assertRaises(Closed) as closed:
            client.recv()
        self.assertEqual((closed.exception.code, closed.exception.reason), (1007, REASON_INVALID_UTF8))

    def test_oversize_text_closes(self):
        # 8192 个字符以内照常处理（不是合法信封，只记日志）
        client = connect(self.a_token)
        self.addCleanup(client.close)
        client.send("x" * 8192)
        client.send("ping")
        self.assertEqual(client.recv(), "pong")
        # 超过 8192 个字符：1009（Tomcat 的文本消息缓冲上限）；长度按 UTF-16 码元数计，增补平面字符算两个
        for text in ("x" * 8193, "😀" * 4097):
            client = connect(self.a_token)
            self.addCleanup(client.close)
            client.send(text)
            with self.assertRaises(Closed) as closed:
                client.recv()
            self.assertEqual((closed.exception.code, closed.exception.reason), (1009, REASON_TEXT_TOO_BIG), len(text))
        # 超过 64 KB 的读取上限：由 WebSocket 库以 1009 关闭，不带原因
        client = connect(self.a_token)
        self.addCleanup(client.close)
        client.send("x" * 70_000)
        with self.assertRaises(Closed) as closed:
            client.recv()
        self.assertEqual(closed.exception.code, 1009)

    def test_closed_after_logout(self):
        # Node 特有：定期复核会话凭据，登出后以 4401 TOKEN_INVALID 关闭
        interval = credential_check_millis()
        if interval > 2000:
            self.skipTest("凭据复核间隔 %d ms，跑本用例请加 --server-env "
                          "YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL=1s" % interval)
        _, token, _ = new_admin(self.tenant)
        client = connect(token)
        client.send("ping")
        self.assertEqual(client.recv(), "pong")
        self.assertEqual(request("POST", "/admin-api/system/auth/logout", headers=bearer(token, self.tenant)), ok(True))
        with self.assertRaises(Closed) as closed:
            client.recv(timeout=interval / 1000 + 8)
        self.assertEqual((closed.exception.code, closed.exception.reason), (4401, "TOKEN_INVALID"))
        # 其它用户的连接不受影响
        other = connect(self.b_token)
        other.send("ping")
        self.assertEqual(other.recv(), "pong")
        other.close()


@SKIP_WS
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
        # transport=SSE：WebSocket 连接收不到（SSE 关闭时不发送，开启时只发给 SSE 连接），仍返回 true
        self.assertEqual(self.push(id=notice_id, transport="SSE"), ok(True))
        a.recv_none()
        for client in (a, b, c):
            client.close()

    def test_push_validation(self):
        notice_id = self.create_notice()
        bad = error(400, "推送方式必须是 WEBSOCKET 或 SSE")
        self.assertEqual(self.push(id=notice_id, transport="sse"), bad)
        self.assertEqual(self.push(id=notice_id, transport=["WEBSOCKET", "WEBSOCKET"]), bad)
        # 先查公告：不存在时按系统异常，即使推送方式不合法
        self.assertEqual(self.push(id=notice_id + 1_000_000, transport="sse"), SYSTEM_ERROR)
        self.assertEqual(self.push(), error(400, "请求参数缺失:id"))
        # 另一个租户的公告按不存在处理
        other = api("POST", "/system/notice/push", token=self.c_token, tenant_id=self.other, query={"id": notice_id})
        self.assertEqual(other, SYSTEM_ERROR)
        _, _, username, password = granted_user(self.tenant, ["system:notice:query"])
        self.assertEqual(self.push(token=login_token(self.tenant, username, password), id=notice_id), FORBIDDEN)


if __name__ == "__main__":
    unittest.main()
