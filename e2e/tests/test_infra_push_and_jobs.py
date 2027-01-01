"""通知公告、站内信、定时任务、Redis 监控、WebSocket / SSE的 HTTP E2E：只经 HTTP 与原始套接字驱动真实服务。

链路：公告增改查 → WebSocket（刷新令牌）在线接收公告推送与演示消息 → 站内信模板 → 发送 → 我的站内信已读；
定时任务创建 → 手动触发 → 执行日志 → 状态切换 → 删除；Redis 监控；SSE 配置与演示消息
（默认关闭时返回 501；以 `--server-env YUDAO_SSE_ENABLE=true` 运行时走真实 SSE 连接）。
WebSocket 与 SSE 独立开关：另加 `--server-env YUDAO_WEBSOCKET_ENABLE=false` 时 `/infra/ws` 不再升级、
公告的 WebSocket 推送静默成功，`get-config` 报 `websocketEnabled=false`，SSE 用例照常运行。

断言来源（Java 基线 9be291b8）：NoticeController、NotifyTemplateServiceImpl、NotifySendServiceImpl、
NotifyMessageController、JobServiceImpl、JobHandlerInvoker、RedisController、infra SseController、
DemoWebSocketMessageListener。
"""

import base64
import hashlib
import io
import json
import os
import socket
import struct
import time
import unittest
import urllib.parse
from types import SimpleNamespace

from e2e_support import env, request, root_admin, server_env
from support.workflow_fixtures import ok
from test_auth_login import login
from ws_support import Closed, _read_chunked, _Socket

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def headers_of(token):
    return {"tenant-id": root_admin()["tenant_id"], "Authorization": "Bearer " + token}


def _address(base_url=None):
    url = urllib.parse.urlparse(base_url or env("E2E_BASE_URL"))
    return url.hostname, url.port


def _read_headers(sock):
    data = b""
    while not data.endswith(b"\r\n\r\n"):
        chunk = sock.recv(1)
        if not chunk:
            break
        data += chunk
    return data.decode("latin-1")


def _recv_exact(sock, size):
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("连接已关闭")
        data += chunk
    return data


class WebSocket:
    """最小的 WebSocket 客户端（RFC 6455，文本帧），只用标准库。"""

    def __init__(self, token, base_url=None):
        host, port = _address(base_url)
        self.sock = socket.create_connection((host, port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((
            f"GET /infra/ws?token={token} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode())
        self.response = _read_headers(self.sock)
        self.status = int(self.response.split(" ", 2)[1]) if self.response else 0
        if self.status == 101:
            accept = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode()).digest()).decode()
            assert f"sec-websocket-accept: {accept}".lower() in self.response.lower(), self.response

    def send(self, text):
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        length = len(payload)
        if length < 126:
            header = struct.pack("!BB", 0x81, 0x80 | length)
        elif length < 65536:
            header = struct.pack("!BBH", 0x81, 0x80 | 126, length)
        else:
            header = struct.pack("!BBQ", 0x81, 0x80 | 127, length)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def recv(self, timeout=3.0):
        """下一条文本帧；超时或关闭时返回 None。"""
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self.sock.settimeout(remaining)
            try:
                first, second = _recv_exact(self.sock, 2)
                length = second & 0x7F
                if length == 126:
                    length = struct.unpack("!H", _recv_exact(self.sock, 2))[0]
                elif length == 127:
                    length = struct.unpack("!Q", _recv_exact(self.sock, 8))[0]
                payload = _recv_exact(self.sock, length)
            except (socket.timeout, ConnectionError):
                return None
            opcode = first & 0x0F
            if opcode == 0x1:
                return payload.decode("utf-8")
            if opcode == 0x8:
                return None

    def close(self):
        self.sock.close()


class SseStream:
    """原始 TCP 上的 SSE 连接。"""

    def __init__(self, token, query="?clientId=e2e", base_url=None):
        host, port = _address(base_url)
        self.sock = socket.create_connection((host, port), timeout=5)
        self.sock.sendall((
            f"GET /infra/sse/connect{query} HTTP/1.1\r\nHost: {host}:{port}\r\nAccept: text/event-stream\r\n"
            f"tenant-id: {root_admin()['tenant_id']}\r\nAuthorization: Bearer {token}\r\n\r\n"
        ).encode())
        self.buffer = ""

    def read_until(self, needle, timeout=5.0):
        deadline = time.monotonic() + timeout
        while needle not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                return False
            if not chunk:
                return False
            self.buffer += chunk.decode("utf-8", "replace")
        return True

    def close(self):
        self.sock.close()


def websocket_enabled():
    """服务的 WebSocket 开关（`YUDAO_WEBSOCKET_ENABLE`，默认开启）。"""
    return server_env().get("YUDAO_WEBSOCKET_ENABLE", "true") != "false"


def read_json_body(test, ws):
    """未升级时的 JSON 响应体：读满再解析（单次 recv 可能只读到一部分，截断 UTF-8）。
    分块传输与 Content-Length 都接受：固定 Java 的 Tomcat 10.1.55 实跑是分块。"""
    headers = {}
    for line in ws.response.split("\r\n")[1:]:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    ws.sock.settimeout(3)
    if headers.get("transfer-encoding", "").lower() == "chunked":
        body = _read_chunked(_Socket(ws.sock))
    else:
        test.assertIn("content-length", headers, ws.response)
        body = _recv_exact(ws.sock, int(headers["content-length"]))
    return json.loads(body.decode("utf-8"))


def assert_websocket_not_upgraded(test, token):
    """WebSocket 关闭时 `/infra/ws` 没有路由：已登录的未知地址，HTTP 200 的 JSON 404，不升级。"""
    ws = WebSocket(token)
    try:
        test.assertEqual(ws.status, 200, ws.response)
        body = read_json_body(test, ws)
        test.assertEqual((body["code"], body["msg"]), (404, "请求地址不存在:infra/ws"))
    finally:
        ws.close()


def wait_for(fetch, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = fetch()
        if value:
            return value
        time.sleep(0.2)
    return None


class ReadJsonBodyTest(unittest.TestCase):
    """夹具 read_json_body 自身的行为，不连接服务：每次 recv 只给一个字节。"""

    BODY = '{"code":404,"msg":"请求地址不存在:infra/ws","data":null}'.encode("utf-8")

    def read(self, header, payload):
        stream = io.BytesIO(payload)
        sock = SimpleNamespace(recv=lambda size: stream.read(min(size, 1)), settimeout=lambda seconds: None)
        body = read_json_body(self, SimpleNamespace(response=f"HTTP/1.1 200 \r\n{header}\r\n\r\n", sock=sock))
        self.assertEqual(body, {"code": 404, "msg": "请求地址不存在:infra/ws", "data": None})
        return stream.read()

    def test_chunked(self):
        # 第一条是固定 Java 对关闭 WebSocket 的握手请求的实际响应体，第二条的分块切在一个汉字中间
        for parts in ([self.BODY], [self.BODY[:20], self.BODY[20:]]):
            with self.subTest(chunks=len(parts)):
                payload = b"".join(b"%x\r\n%s\r\n" % (len(part), part) for part in parts) + b"0\r\n\r\n"
                self.assertEqual(self.read("Transfer-Encoding: chunked", payload + b"next"), b"next")

    def test_content_length(self):
        self.assertEqual(self.read(f"content-length: {len(self.BODY)}", self.BODY + b"next"), b"next")

    def test_incomplete_or_unknown_length(self):
        with self.assertRaises(Closed):
            self.read("Transfer-Encoding: chunked", b"%x\r\n%s\r\n" % (len(self.BODY), self.BODY))
        with self.assertRaises(ConnectionError):
            self.read(f"Content-Length: {len(self.BODY)}", self.BODY[:-1])
        with self.assertRaises(AssertionError):
            self.read("Content-Type: application/json", self.BODY)


class PushAndJobsTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        data = ok(login())
        cls.token = data["accessToken"]
        cls.refresh = data["refreshToken"]
        cls.user_id = int(data["userId"])
        cls.headers = headers_of(cls.token)

    def call(self, method, path, body=None):
        return request(method, path, headers=self.headers, body=body)

    def test_notice_and_websocket_push(self):
        body = self.call("POST", "/admin-api/system/notice/create", {"title": "", "type": 1})
        self.assertEqual((body["code"], body["msg"]), (400, "请求参数不正确:公告标题不能为空"))
        title = "e2e-notice-" + os.urandom(6).hex()
        notice_id = int(ok(self.call("POST", "/admin-api/system/notice/create",
                                     {"title": "e2e 公告", "type": 1, "content": "<p>e2e</p>", "status": 0})))
        ok(self.call("PUT", "/admin-api/system/notice/update", {"id": notice_id, "title": title, "type": 2}))
        got = ok(self.call("GET", f"/admin-api/system/notice/get?id={notice_id}"))
        self.assertEqual((got["title"], got["type"], got["content"]), (title, 2, "<p>e2e</p>"))
        page = ok(self.call("GET", "/admin-api/system/notice/page?pageNo=1&pageSize=10&title=" + title))
        self.assertEqual(page["total"], 1)

        if not websocket_enabled():
            # WebSocket 关闭：不升级；公告的 WebSocket 推送静默成功（Java 未注入发送器时同样直接返回）
            assert_websocket_not_upgraded(self, self.refresh)
            self.assertTrue(ok(self.call("POST", f"/admin-api/system/notice/push?id={notice_id}")))
            ok(self.call("DELETE", f"/admin-api/system/notice/delete?id={notice_id}"))
            return
        # 无令牌和无效令牌的空响应由 WebSocketHandshakeTest.test_not_upgraded_without_login 验证。
        ws = WebSocket(self.refresh)
        self.assertEqual(ws.status, 101, ws.response)
        try:
            ws.send("ping")
            self.assertEqual(ws.recv(), "pong")
            ok(self.call("POST", f"/admin-api/system/notice/push?id={notice_id}"))
            frame = json.loads(ws.recv())
            self.assertEqual(frame["type"], "notice-push")
            content = json.loads(frame["content"])
            self.assertEqual((int(content["id"]), content["title"]), (notice_id, title))
            ws.send(json.dumps({"type": "demo-message-send", "content": json.dumps({"text": "e2e-hi"})}))
            frame = json.loads(ws.recv())
            self.assertEqual(frame["type"], "demo-message-receive")
            self.assertEqual(json.loads(frame["content"]), {"fromUserId": self.user_id, "text": "e2e-hi", "single": False})
        finally:
            ws.close()
        body = self.call("POST", f"/admin-api/system/notice/push?id={notice_id}&transport=MQ")
        self.assertEqual((body["code"], body["msg"]), (400, "推送方式必须是 WEBSOCKET 或 SSE"))
        ok(self.call("DELETE", f"/admin-api/system/notice/delete?id={notice_id}"))
        body = self.call("DELETE", f"/admin-api/system/notice/delete?id={notice_id}")
        self.assertEqual((body["code"], body["msg"]), (1_002_008_001, "当前通知公告不存在"))

    def test_notify_template_and_messages(self):
        template = {"name": "e2e 模板", "code": "e2e-notify", "type": 1, "nickname": "系统",
                    "content": "{name} 你好，{n} 条待办", "status": 0}
        template_id = int(ok(self.call("POST", "/admin-api/system/notify-template/create", template)))
        body = self.call("POST", "/admin-api/system/notify-template/create", template)
        self.assertEqual((body["code"], body["msg"]), (1_002_026_001, "已经存在编码为【e2e-notify】的站内信模板"))
        self.assertEqual(ok(self.call("GET", f"/admin-api/system/notify-template/get?id={template_id}"))["params"],
                         ["name", "n"])
        send = {"userId": self.user_id, "userType": 2, "templateCode": "e2e-notify", "templateParams": {"name": "芋艿"}}
        body = self.call("POST", "/admin-api/system/notify-template/send-notify", send)
        self.assertEqual((body["code"], body["msg"]), (1_002_028_000, "模板参数(n)缺失"))
        before = ok(self.call("GET", "/admin-api/system/notify-message/get-unread-count"))
        send["templateParams"]["n"] = 2
        message_id = int(ok(self.call("POST", "/admin-api/system/notify-template/send-notify", send)))
        self.assertEqual(ok(self.call("GET", "/admin-api/system/notify-message/get-unread-count")), before + 1)
        latest = ok(self.call("GET", "/admin-api/system/notify-message/get-unread-list?size=1"))[0]
        self.assertEqual(int(latest["id"]), message_id)
        self.assertEqual(latest["templateContent"], "芋艿 你好，2 条待办")
        ok(self.call("PUT", f"/admin-api/system/notify-message/update-read?ids={message_id}"))
        got = ok(self.call("GET", f"/admin-api/system/notify-message/get?id={message_id}"))
        self.assertTrue(got["readStatus"])
        self.assertIsInstance(got["readTime"], int)
        page = ok(self.call("GET", "/admin-api/system/notify-message/page?pageNo=1&pageSize=10&templateCode=e2e-notify"))
        self.assertEqual(page["total"], 1)
        ok(self.call("PUT", "/admin-api/system/notify-message/update-all-read"))
        self.assertEqual(ok(self.call("GET", "/admin-api/system/notify-message/get-unread-count")), 0)
        ok(self.call("DELETE", f"/admin-api/system/notify-template/delete?id={template_id}"))

    def test_job_trigger_and_logs(self):
        body = self.call("POST", "/admin-api/infra/job/create",
                         {"name": "e2e", "handlerName": "tokenCleanJob", "cronExpression": "0 0 3 * * *",
                          "retryCount": 0, "retryInterval": 0})
        self.assertEqual((body["code"], body["msg"]), (1_001_001_005, "CRON 表达式不正确"))
        job = {"name": "e2e 令牌清理", "handlerName": "tokenCleanJob", "cronExpression": "0 0 3 * * ?",
               "retryCount": 0, "retryInterval": 0}
        job_id = int(ok(self.call("POST", "/admin-api/infra/job/create", job)))
        self.assertEqual(ok(self.call("GET", f"/admin-api/infra/job/get?id={job_id}"))["status"], 1)
        # Java JobController 使用连字符路径，Node/Rust 已按固定基线注册该路由。
        times = ok(self.call("GET", f"/admin-api/infra/job/get-next-times?id={job_id}&count=3"))
        self.assertEqual(len(times), 3)
        self.assertTrue(times[0] < times[1] < times[2])
        ok(self.call("PUT", f"/admin-api/infra/job/trigger?id={job_id}"))
        page = wait_for(lambda: ok(self.call(
            "GET", f"/admin-api/infra/job-log/page?pageNo=1&pageSize=10&jobId={job_id}&status=1"))["list"])
        self.assertTrue(page, "触发后应有成功日志")
        self.assertTrue(page[0]["result"].startswith("定时执行清理刷新令牌数量 "), page[0])
        self.assertEqual(page[0]["executeIndex"], 1)
        ok(self.call("PUT", f"/admin-api/infra/job/update-status?id={job_id}&status=2"))
        body = self.call("PUT", f"/admin-api/infra/job/update-status?id={job_id}&status=2")
        self.assertEqual((body["code"], body["msg"]), (1_001_001_003, "定时任务已经处于该状态，无需修改"))
        ok(self.call("DELETE", f"/admin-api/infra/job/delete?id={job_id}"))
        self.assertIsNone(ok(self.call("GET", f"/admin-api/infra/job/get?id={job_id}")))

    def test_redis_monitor(self):
        data = ok(self.call("GET", "/admin-api/infra/redis/get-monitor-info"))
        self.assertIn("redis_version", data["info"])
        self.assertGreaterEqual(int(data["dbSize"]), 1)
        self.assertTrue(any(stat["command"] == "info" for stat in data["commandStats"]), data["commandStats"])

    def test_sse(self):
        enabled = server_env().get("YUDAO_SSE_ENABLE") == "true"
        config = ok(self.call("GET", "/admin-api/infra/sse/get-config"))
        self.assertEqual(config["sseEnabled"], enabled)
        self.assertEqual(config["websocketEnabled"], websocket_enabled())
        if not enabled:
            self.assertIsNone(config["ssePath"])
            body = self.call("POST", "/admin-api/infra/sse/send-demo", {"text": "hi"})
            self.assertEqual((body["code"], body["msg"]), (501, "SSE 未开启，请配置 yudao.sse.enable=true"))
            return
        self.assertEqual(config["ssePath"], "/infra/sse")
        stream = SseStream(self.token)
        try:
            self.assertTrue(stream.read_until("connected"), stream.buffer)
            self.assertTrue(stream.buffer.startswith("HTTP/1.1 200"), stream.buffer)
            event_id = ok(self.call("POST", "/admin-api/infra/sse/send-demo", {"text": "e2e-sse"}))
            self.assertTrue(stream.read_until("e2e-sse"), stream.buffer)
            self.assertIn("demo-sse-test", stream.buffer)
            self.assertIn(event_id, stream.buffer)
        finally:
            stream.close()

    def test_sse_optional_client_id_preserves_two_connections(self):
        """省略与空串 clientId 的两条 SSE 连接并存（Java 只按非空 clientId 替换）。"""
        if server_env().get("YUDAO_SSE_ENABLE") != "true":
            self.skipTest("SSE disabled")
        first, second = SseStream(self.token, ""), None
        try:
            self.assertTrue(first.read_until("connected"), first.buffer)
            second = SseStream(self.token, "?clientId=")
            self.assertTrue(second.read_until("connected"), second.buffer)
            marker = "e2e-optional-client-id"
            ok(self.call("POST", "/admin-api/infra/sse/send-demo", {"text": marker}))
            self.assertTrue(second.read_until(marker), second.buffer)
            self.assertTrue(first.read_until(marker), first.buffer)
            self.assertNotIn("REPLACED", first.buffer)
        finally:
            first.close()
            if second is not None:
                second.close()

    def test_sse_invalid_client_id_is_http_bad_request(self):
        """非空且不合法的 clientId：Java `ResponseEntity.badRequest()`，HTTP 400。"""
        if server_env().get("YUDAO_SSE_ENABLE") != "true":
            self.skipTest("SSE disabled")
        status, _, _ = request("GET", "/infra/sse/connect?clientId=bad%2Fid",
                               headers=self.headers, raw=True)
        self.assertEqual(status, 400)

    def test_announcement_empty_transport_defaults_to_websocket(self):
        """`transport=` 空串与省略一样取默认 WEBSOCKET（`@RequestParam(defaultValue)`）。"""
        notice = int(ok(self.call("POST", "/admin-api/system/notice/create",
                                  {"title": "transport-default-check", "type": 1, "content": "<p>e2e</p>", "status": 0})))
        if not websocket_enabled():
            self.assertTrue(ok(self.call("POST", f"/admin-api/system/notice/push?id={notice}&transport=")))
            ok(self.call("DELETE", f"/admin-api/system/notice/delete?id={notice}"))
            return
        ws = WebSocket(self.refresh)
        try:
            self.assertEqual(ws.status, 101, ws.response)
            ok(self.call("POST", f"/admin-api/system/notice/push?id={notice}&transport="))
            event = json.loads(ws.recv())
            self.assertEqual(event["type"], "notice-push")
            self.assertEqual(int(json.loads(event["content"])["id"]), notice)
        finally:
            ws.close()
            ok(self.call("DELETE", f"/admin-api/system/notice/delete?id={notice}"))


if __name__ == "__main__":
    unittest.main()
