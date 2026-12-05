"""多实例推送的 HTTP E2E：两个服务实例共用库与消息总线，实例 1 发起的推送到达实例 2 的长连接。

只在 run.sh `--instances 2` 时运行（E2E_BASE_URL_2），例如：
  e2e/rust/run.sh --instances 2 --server-env YUDAO_SSE_ENABLE=true \\
    --server-env YUDAO_WEBSOCKET_SENDER_TYPE=redis --server-env YUDAO_SSE_SENDER_TYPE=redis
服务需带对应的 cargo 特性构建（redis 为 ws-redis，MQ 为 mq-kafka、mq-rabbitmq、mq-rocketmq）。
两种协议的发送器各自选择、各自判断：WebSocket 为 local 时验证推送只到本实例（不跨实例），
SSE 开启且发送器不是 local 时验证跨实例，例如只给 `YUDAO_SSE_SENDER_TYPE=redis` 即「WebSocket 本地 +
SSE 走 Redis」。

断言来源（Java 基线 9be291b8）：RedisWebSocketMessageSender/Consumer、RedisSseMessageSender/Consumer
（及 Kafka、RabbitMQ、RocketMQ 同名类）——发送方只发布到总线，每个实例订阅后投递本实例的连接。
"""

import json
import os
import unittest

from e2e_support import request, server_env
from test_auth_login import login
from test_batch_c import SseStream, WebSocket, headers_of, ok


def _second():
    return os.environ.get("E2E_BASE_URL_2", "")


@unittest.skipUnless(_second(), "需要 run.sh --instances 2")
class PushClusterTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        settings = server_env()
        data = ok(login())
        cls.token = data["accessToken"]
        cls.user_id = int(data["userId"])
        cls.headers = headers_of(cls.token)
        cls.websocket = settings.get("YUDAO_WEBSOCKET_ENABLE", "true") != "false"
        cls.websocket_bus = settings.get("YUDAO_WEBSOCKET_SENDER_TYPE", "local").lower() != "local"
        cls.sse = settings.get("YUDAO_SSE_ENABLE") == "true" \
            and settings.get("YUDAO_SSE_SENDER_TYPE", "local").lower() != "local"

    def call(self, method, path, body=None, base_url=None):
        return request(method, path, headers=self.headers, body=body, base_url=base_url)

    def test_websocket_push_crosses_instances(self):
        """总线发送器：两个实例上的连接都收到；local：只有发起实例上的连接收到。"""
        if not self.websocket:
            self.skipTest("WebSocket 未开启")
        notice_id = int(ok(self.call("POST", "/admin-api/system/notice/create",
                                     {"title": "e2e 集群公告", "type": 1, "content": "<p>c</p>", "status": 0})))
        on_second = WebSocket(self.token, base_url=_second())
        on_first = WebSocket(self.token)
        try:
            self.assertEqual(on_second.status, 101, on_second.response)
            self.assertEqual(on_first.status, 101, on_first.response)
            # 握手完成后连接已登记；先用 ping 确认两条连接都可用
            for ws in (on_second, on_first):
                ws.send("ping")
                self.assertEqual(ws.recv(), "pong")
            # 实例 1 发起：总线发送器时两个实例上的连接都收到，local 时只有实例 1 的连接收到
            receivers = (on_second, on_first) if self.websocket_bus else (on_first,)
            ok(self.call("POST", f"/admin-api/system/notice/push?id={notice_id}"))
            for ws in receivers:
                frame = json.loads(ws.recv(5.0))
                self.assertEqual(frame["type"], "notice-push")
                self.assertEqual(json.loads(frame["content"])["title"], "e2e 集群公告")
            # 实例 1 上的演示监听器单发给自己：总线发送器时实例 2 上的同一用户也收到
            on_first.send(json.dumps({"type": "demo-message-send",
                                      "content": json.dumps({"text": "e2e-cluster", "toUserId": self.user_id})}))
            for ws in receivers:
                frame = json.loads(ws.recv(5.0))
                self.assertEqual(frame["type"], "demo-message-receive")
                self.assertEqual(json.loads(frame["content"]),
                                 {"fromUserId": self.user_id, "text": "e2e-cluster", "single": True})
            if not self.websocket_bus:
                self.assertIsNone(on_second.recv(1.0), "WebSocket local 不应跨实例")
        finally:
            on_second.close()
            on_first.close()
            ok(self.call("DELETE", f"/admin-api/system/notice/delete?id={notice_id}"))

    def test_sse_push_crosses_instances(self):
        if not self.sse:
            self.skipTest("SSE 未开启或 SSE 发送器为 local")
        stream = SseStream(self.token, query="?clientId=e2e-cluster", base_url=_second())
        try:
            self.assertTrue(stream.read_until("connected"), stream.buffer)
            # 经实例 1 发出演示消息，实例 2 的连接收到同一事件编号
            event_id = ok(self.call("POST", "/admin-api/infra/sse/send-demo",
                                    {"text": "e2e-sse-cluster", "toUserId": self.user_id}))
            self.assertTrue(stream.read_until("e2e-sse-cluster", 5.0), stream.buffer)
            self.assertIn(f"id: {event_id}", stream.buffer)
            self.assertIn("event: demo-sse-test", stream.buffer)
        finally:
            stream.close()


if __name__ == "__main__":
    unittest.main()
