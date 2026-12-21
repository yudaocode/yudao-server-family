"""Infra SSE 的 HTTP E2E：/infra/sse/connect、/infra/sse/close 的长连接与关闭，/admin-api/infra/sse/get-config、
send-demo，以及 /system/notice/push 经 SSE 推送。

服务按 Java 默认不开 SSE（yudao.sse.enable=false），这时只跑「关闭」一组；用 run.sh --server-env YUDAO_SSE_ENABLE=true
（可再加 YUDAO_SSE_HEARTBEAT_INTERVAL=1s 覆盖心跳）跑「开启」一组。

断言来源（Java 基线 yudao-boot-mini master-jdk17 @ 9be291b8，摘要见 output/go/ws-sse-contract.md §6）：
- framework.sse 的 SseController（未登录由 Spring Security 返回 401 结果；clientId 不合法 400 空体；close 不在本节点 false、
  他人 403、自己的发 close CLIENT_CLOSE）、SseResponseHeaderSupport（响应头）、SseEventEncoder 与 Spring 6.2.19
  SseEventBuilderImpl（retry/event/id/data 行与心跳注释）、SseEmitterSessionManager（同用户同 clientId 顶替，旧连接收
  close REPLACED）、SseMessageSender（按消息租户投递）
- module-infra 的 SseController（get-config 字段与 SSE 关闭时的 null；send-demo 先校验请求体、再判 infra:sse:send，SSE 关闭
  时 501；未指定接收人发给本租户全部管理员）、SseConfigRespVO、SseDemoSendReqVO
- NoticeController#push（transport=SSE 时经 SseSenderApi 发 notice-push，内容同 WebSocket）
"""

import json
import re
import unittest

from e2e_support import create_tenant, request, root_admin, server_bool
from sse_support import Stream, close_connection, compact, data_of
from test_auth_login import UNAUTHORIZED, bearer
from test_system_admin import FORBIDDEN, api, error, granted_user, invalid, login_token, ok, tag
from ws_support import duration_millis, websocket_enabled
from ws_support import new_admin as ws_admin

SSE_ENABLED = server_bool("YUDAO_SSE_ENABLE", False)
NOT_ENABLED = error(501, "SSE 未开启，请配置 yudao.sse.enable=true")
RETRY_MILLIS = duration_millis("YUDAO_SSE_RETRY_INTERVAL", 5000)


def new_admin(tenant_id):
    return ws_admin(tenant_id, "e2esse")[:2]


def expected_heartbeat_millis():
    """YUDAO_SSE_HEARTBEAT_INTERVAL 的毫秒数：未设置 25000。"""
    return duration_millis("YUDAO_SSE_HEARTBEAT_INTERVAL", 25000)


def event_frame(stream, timeout=10):
    # WHATWG 9.2.6：只去掉字段分隔冒号后的一个可选空格，保留字段顺序和内容。
    return re.sub(r"^(retry|event|id|data): ", r"\1:", stream.next(timeout=timeout), flags=re.MULTILINE)


def connected_id(case, stream):
    frame = event_frame(stream)
    case.assertTrue(frame.startswith(f"retry:{RETRY_MILLIS}\nevent:connected\ndata:"), frame)
    data = data_of(frame)
    case.assertEqual(list(data), ["connectionId", "heartbeatInterval", "retryInterval", "serverTime"])
    case.assertRegex(data["connectionId"], r"^sse:[0-9a-f]{32}$")
    return data["connectionId"]


@unittest.skipIf(SSE_ENABLED, "服务开启了 SSE")
class SseDisabledTest(unittest.TestCase):
    maxDiff = None

    def test_config_and_send_demo(self):
        body = api("GET", "/infra/sse/get-config")
        self.assertCountEqual(list(body["data"]), ["sseEnabled", "ssePath", "sseHeartbeatInterval", "sseRetryInterval",
                                              "websocketEnabled"])
        self.assertEqual(body, ok({"sseEnabled": False, "ssePath": None, "sseHeartbeatInterval": None,
                                   "sseRetryInterval": None, "websocketEnabled": websocket_enabled()}))
        self.assertEqual(api("POST", "/infra/sse/send-demo", body={"text": "你好"}), NOT_ENABLED)
        # 请求体校验先于 501
        self.assertEqual(api("POST", "/infra/sse/send-demo", body={"text": ""}), invalid("消息内容不能为空"))

    def test_no_connect_route(self):
        # 连接与关闭接口没有登记：已登录按资源不存在 404，未登录 401
        root = root_admin()
        token = login_token(root["tenant_id"], root["username"], root["password"])
        for headers in (None, {"tenant-id": str(root["tenant_id"])}):
            with self.subTest(headers=headers):
                stream = Stream(token, headers=headers)
                self.assertEqual((stream.status, json.loads(stream.body())),
                                 (200, error(404, "请求地址不存在:infra/sse/connect")))
        stream = Stream()
        self.assertEqual((stream.status, json.loads(stream.body())), (200, UNAUTHORIZED))

    def test_no_connect_or_close_route(self):
        root = root_admin()
        token = login_token(root["tenant_id"], root["username"], root["password"])
        self.assertEqual(close_connection(token, "sse:none", root["tenant_id"]),
                         error(404, "请求地址不存在:infra/sse/close"))
        self.assertEqual(request("POST", "/infra/sse/close?connectionId=sse:none"), UNAUTHORIZED)


@unittest.skipUnless(SSE_ENABLED, "服务没有开启 SSE（--server-env YUDAO_SSE_ENABLE=true）")
class SseEnabledTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tenant = create_tenant("e2e-sse-" + tag())
        cls.a_id, cls.a_token, _ = ws_admin(cls.tenant, "e2esse")
        cls.b_id, cls.b_token, _ = ws_admin(cls.tenant, "e2esse")
        cls.other = create_tenant("e2e-sse-other-" + tag())
        cls.c_id, cls.c_token, _ = ws_admin(cls.other, "e2esse")

    def send_demo(self, body, token=None, tenant_id=None):
        return api("POST", "/infra/sse/send-demo", token=token or self.a_token, tenant_id=tenant_id or self.tenant,
                   body=body)

    def heartbeat_millis(self):
        return api("GET", "/infra/sse/get-config", token=self.a_token, tenant_id=self.tenant)["data"]["sseHeartbeatInterval"]

    def test_config(self):
        body = api("GET", "/infra/sse/get-config", token=self.a_token, tenant_id=self.tenant)
        self.assertEqual(body, ok({"sseEnabled": True, "ssePath": "/infra/sse",
                                   "sseHeartbeatInterval": expected_heartbeat_millis(), "sseRetryInterval": RETRY_MILLIS,
                                   "websocketEnabled": websocket_enabled()}))

    def test_connect_rejections_and_headers(self):
        stream = Stream()
        self.assertEqual((stream.status, json.loads(stream.body())), (200, UNAUTHORIZED))
        stream = Stream(query={"token": "e2e-invalid"})
        self.assertEqual((stream.status, json.loads(stream.body())), (200, UNAUTHORIZED))
        for query in ({"clientId": "a.b"}, {"clientId": "x" * 65}, {"clientId": ["a", "b"]}):
            stream = Stream(self.a_token, query)
            self.assertEqual((stream.status, stream.body(), stream.headers.get("content-type")), (400, b"", None), query)
        # 方法不匹配：已登录 405
        stream = Stream(self.a_token, method="POST")
        self.assertEqual(json.loads(stream.body()),
                         error(405, "请求方法不正确:Request method 'POST' is not supported"))

        # 令牌放在 token 参数里也可以（EventSource 不能带请求头）；clientId 为空串按没有
        stream = Stream(query={"token": self.a_token, "clientId": ""})
        self.assertEqual(stream.status, 200)
        self.assertEqual({k: stream.headers.get(k) for k in ("content-type", "cache-control", "x-accel-buffering",
                                                             "connection", "transfer-encoding")},
                         {"content-type": "text/event-stream;charset=UTF-8", "cache-control": "no-cache, no-transform",
                          "x-accel-buffering": "no", "connection": "keep-alive", "transfer-encoding": "chunked"})
        frame = event_frame(stream)
        data = data_of(frame)
        self.assertEqual((data["heartbeatInterval"], data["retryInterval"]), (self.heartbeat_millis(), RETRY_MILLIS))
        self.assertIsInstance(data["serverTime"], int)
        stream.close()

    def test_send_demo_single_and_broadcast(self):
        a, b, c = Stream(self.a_token), Stream(self.b_token), Stream(self.c_token)
        for stream in (a, b, c):
            connected_id(self, stream)
        body = self.send_demo({"toUserId": self.b_id, "text": "单发 <&>\n第二行"})
        self.assertEqual(body["code"], 0, body)
        event_id = body["data"]
        self.assertRegex(event_id, r"^[0-9a-f]{32}$")
        frame = event_frame(b)
        lines = frame.split("\n")
        self.assertEqual(lines[:2], ["event:demo-sse-test", "id:" + event_id])
        data = data_of(frame)
        self.assertCountEqual(list(data), ["type", "content", "eventId", "timestamp"])
        self.assertEqual((data["type"], data["eventId"]), ("demo-sse-test", event_id))
        self.assertEqual(data["content"], compact({"fromUserId": self.a_id, "text": "单发 <&>\n第二行", "single": True}))
        self.assertIsInstance(data["timestamp"], int)
        # 不指定接收人：本租户全部管理员；另一个租户收不到（之后收到的第一条是发给它自己的）
        broadcast = self.send_demo({"text": "群发"})["data"]
        for stream in (a, b):
            data = data_of(event_frame(stream))
            self.assertEqual((data["eventId"], json.loads(data["content"])),
                             (broadcast, {"fromUserId": self.a_id, "text": "群发", "single": False}))
        own = self.send_demo({"text": "另一个租户"}, token=self.c_token, tenant_id=self.other)["data"]
        self.assertEqual(data_of(event_frame(c))["eventId"], own)
        for stream in (a, b, c):
            stream.close()

    def test_send_demo_validation(self):
        self.assertEqual(self.send_demo({}), invalid("消息内容不能为空"))
        self.assertEqual(self.send_demo({"text": ""}), invalid("消息内容不能为空"))
        self.assertEqual(self.send_demo({"text": "字" * 501}), invalid("消息内容不能超过 500 个字符"))
        self.assertEqual(self.send_demo({"text": "字" * 500})["code"], 0)
        _, _, username, password = granted_user(self.tenant, ["infra:sse:query"])
        token = login_token(self.tenant, username, password)
        self.assertEqual(self.send_demo({"text": "x"}, token=token), FORBIDDEN)
        # 校验先于权限码
        self.assertEqual(self.send_demo({"text": ""}, token=token), invalid("消息内容不能为空"))
        # get-config 不要求权限码
        self.assertEqual(api("GET", "/infra/sse/get-config", token=token, tenant_id=self.tenant)["code"], 0)

    def test_close(self):
        a = Stream(self.a_token)
        a_id = connected_id(self, a)
        self.assertEqual(close_connection(self.a_token, "sse:none", self.tenant), ok(False))
        self.assertEqual(close_connection(self.a_token, None, self.tenant), error(400, "请求参数缺失:connectionId"))
        self.assertEqual(close_connection(self.b_token, a_id, self.tenant), FORBIDDEN)
        # 另一个租户的用户也不能关（按连接的租户比对）
        self.assertEqual(close_connection(self.c_token, a_id, self.other), FORBIDDEN)
        self.assertEqual(request("POST", "/infra/sse/close?connectionId=" + a_id), UNAUTHORIZED)
        self.assertEqual(close_connection(self.a_token, a_id, self.tenant), ok(True))
        self.assertEqual(event_frame(a), "event:close\ndata:" + compact({"reason": "CLIENT_CLOSE", "reconnect": False,
                                                                   "message": "客户端主动关闭"}) + "\n\n")
        a.expect_end(self)
        self.assertEqual(close_connection(self.a_token, a_id, self.tenant), ok(False))

    def test_client_id_replace(self):
        first = Stream(self.a_token, {"clientId": "e2e-tab"})
        connected_id(self, first)
        other = Stream(self.a_token, {"clientId": "e2e-other"})
        connected_id(self, other)
        fresh = Stream(self.a_token, {"clientId": "e2e-tab"})
        connected_id(self, fresh)
        self.assertEqual(event_frame(first), "event:close\ndata:" + compact({
            "reason": "REPLACED", "reconnect": False, "message": "同一客户端重新连接，旧连接被替换"}) + "\n\n")
        first.expect_end(self)
        sent = self.send_demo({"toUserId": self.a_id, "text": "仍在线"})["data"]
        for stream in (other, fresh):
            self.assertEqual(data_of(event_frame(stream))["eventId"], sent)
            stream.close()

    def test_heartbeat(self):
        interval = self.heartbeat_millis()
        self.assertGreater(interval, 0)
        self.assertLessEqual(interval, 60000)
        stream = Stream(self.a_token)
        connected_id(self, stream)
        stream.conn.sock.settimeout(interval / 1000 + 5)
        frame = stream.next_raw()
        self.assertRegex(frame, r"^: ?ping \d+\n\n$")
        stream.close()

    def test_closed_after_logout(self):
        # 复核凭据和心跳可以是不同定时器，登出后应发 close 事件（reason TOKEN_INVALID）并结束
        interval = self.heartbeat_millis()
        self.assertGreater(interval, 0)
        self.assertLessEqual(interval, 60000)
        _, token, _ = ws_admin(self.tenant, "e2esse")
        stream = Stream(token)
        connected_id(self, stream)
        self.assertEqual(request("POST", "/admin-api/system/auth/logout", headers=bearer(token, self.tenant)), ok(True))
        self.assertEqual(event_frame(stream, timeout=max(25, interval / 1000) + 10), "event:close\ndata:" + compact({
            "reason": "TOKEN_INVALID", "reconnect": False, "message": "访问令牌已失效，请重新登录"}) + "\n\n")
        stream.expect_end(self)
        # 其它用户的连接不受影响
        other = Stream(self.b_token)
        connected_id(self, other)
        sent = self.send_demo({"toUserId": self.b_id, "text": "仍在线"})["data"]
        self.assertEqual(data_of(event_frame(other))["eventId"], sent)
        other.close()

    def test_notice_push_over_sse(self):
        created = api("POST", "/system/notice/create", token=self.a_token, tenant_id=self.tenant,
                      body={"title": "e2e SSE 推送 " + tag(), "type": 2, "content": "内容", "status": 0})
        self.assertEqual(created["code"], 0, created)
        notice_id = created["data"]
        a, b, c = Stream(self.a_token), Stream(self.b_token), Stream(self.c_token)
        for stream in (a, b, c):
            connected_id(self, stream)
        self.assertEqual(api("POST", "/system/notice/push", token=self.a_token, tenant_id=self.tenant,
                             query={"id": notice_id, "transport": "SSE"}), ok(True))
        for stream in (a, b):
            frame = event_frame(stream)
            self.assertTrue(frame.startswith("event:notice-push\nid:"), frame)
            content = json.loads(data_of(frame)["content"])
            self.assertCountEqual(list(content), ["createTime", "updateTime", "creator", "updater", "deleted", "id", "title",
                                             "type", "content", "status"])
            self.assertEqual((content["id"], content["type"], content["content"]), (notice_id, 2, "内容"))
        # 经 WebSocket 推送时 SSE 连接收不到；另一个租户收不到
        self.assertEqual(api("POST", "/system/notice/push", token=self.a_token, tenant_id=self.tenant,
                             query={"id": notice_id}), ok(True))
        marker = self.send_demo({"toUserId": self.a_id, "text": "标记"})["data"]
        self.assertEqual(data_of(event_frame(a))["eventId"], marker)
        own = self.send_demo({"text": "另一个租户"}, token=self.c_token, tenant_id=self.other)["data"]
        self.assertEqual(data_of(event_frame(c))["eventId"], own)
        for stream in (a, b, c):
            stream.close()


if __name__ == "__main__":
    unittest.main()
