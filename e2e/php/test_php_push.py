"""PHP 推送网关（Workerman）的专属用例：Go 共用用例没有覆盖的握手分支、网关路径边界，以及 php/AGENTS.md 第 13 节登记的
「连接定期复核凭据」差异（登出后 WebSocket 以 4401 TOKEN_INVALID 关闭、SSE 收到 close TOKEN_INVALID 后结束）。

复核用例要求 run.sh --server-env YUDAO_PUSH_RECHECK_INTERVAL=1s（默认 25 秒时跳过）；SSE 用例另要求 YUDAO_SSE_ENABLE=true。
"""

import json
import unittest
import urllib.parse

from e2e_support import create_admin, create_tenant, request, server_bool, server_env
from test_auth_login import UNAUTHORIZED, bearer, login, tenant_headers
from test_infra_sse import Stream, compact, connected_id
from test_system_admin import error, ok, tag
from ws_support import Client, Closed, raw_http

SSE_ENABLED = server_bool("YUDAO_SSE_ENABLE", False)
UPGRADE = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13"}


def recheck_millis():
    value = server_env().get("YUDAO_PUSH_RECHECK_INTERVAL", "")
    if value == "":
        return 25000
    if value.isdigit():
        return int(value)
    if value.endswith("ms") and value[:-2].isdigit():
        return int(value[:-2])
    if value.endswith("s") and value[:-1].isdigit():
        return int(value[:-1]) * 1000
    raise RuntimeError("用例不认识的复核间隔写法：" + value)


def new_admin(tenant_id):
    username, password = "e2epush" + tag(), "Pw" + tag()
    user_id = create_admin(tenant_id, username, password)
    body = login(username, password, headers=tenant_headers(tenant_id))
    assert body["code"] == 0, body
    return user_id, body["data"]["accessToken"]


def logout(token, tenant_id):
    return request("POST", "/admin-api/system/auth/logout", headers=bearer(token, tenant_id))


class GatewayBoundaryTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tenant = create_tenant("e2e-push-php-" + tag())
        cls.user_id, cls.token = new_admin(cls.tenant)

    def test_handshake_without_key(self):
        # Spring AbstractHandshakeHandler：版本之后检查 Sec-WebSocket-Key，缺少时 400 空响应体
        status, headers, body, _ = raw_http("GET", "/infra/ws?token=" + self.token, UPGRADE)
        self.assertEqual((status, body, headers.get("content-type")), (400, b"", None))

    def test_invalid_client_id_is_ignored(self):
        # clientId 不合法时按没有 clientId 处理，两条连接互不顶替
        first = Client("/infra/ws?" + urllib.parse.urlencode({"token": self.token, "clientId": "a.b"}))
        second = Client("/infra/ws?" + urllib.parse.urlencode({"token": self.token, "clientId": "a.b"}))
        for client in (first, second):
            client.send("ping")
            self.assertEqual(client.recv(), "pong")
            client.close()

    @unittest.skipUnless(SSE_ENABLED, "服务没有开启 SSE")
    def test_sse_close_wrong_method(self):
        status, _, body = request("GET", "/infra/sse/close?connectionId=x", headers=bearer(self.token, self.tenant),
                                  raw=True)
        self.assertEqual((status, json.loads(body)), (200, error(405, "请求方法不正确:Request method 'GET' is not supported")))

    @unittest.skipIf(SSE_ENABLED, "服务开启了 SSE")
    def test_sse_close_without_controller(self):
        self.assertEqual(request("POST", "/infra/sse/close?connectionId=x", headers=bearer(self.token, self.tenant)),
                         error(404, "请求地址不存在:infra/sse/close"))
        self.assertEqual(request("POST", "/infra/sse/close?connectionId=x"), UNAUTHORIZED)


class CredentialRecheckTest(unittest.TestCase):
    """与 Java 的差异：网关定期用建连令牌复核，令牌失效后断开（Java WebSocket 只在握手时校验）。"""

    @classmethod
    def setUpClass(cls):
        if recheck_millis() > 3000:
            raise unittest.SkipTest("复核间隔 %d ms，跑本组请加 --server-env YUDAO_PUSH_RECHECK_INTERVAL=1s" % recheck_millis())
        cls.tenant = create_tenant("e2e-recheck-" + tag())

    def test_websocket_closed_after_logout(self):
        _, token = new_admin(self.tenant)
        _, other_token = new_admin(self.tenant)
        client = Client("/infra/ws?token=" + token)
        other = Client("/infra/ws?token=" + other_token)
        client.send("ping")
        self.assertEqual(client.recv(), "pong")
        self.assertEqual(logout(token, self.tenant), ok(True))
        with self.assertRaises(Closed) as closed:
            client.recv(timeout=recheck_millis() / 1000 * 3 + 2)
        self.assertEqual((closed.exception.code, closed.exception.reason), (4401, "TOKEN_INVALID"))
        # 另一个用户的连接不受影响
        other.send("ping")
        self.assertEqual(other.recv(), "pong")
        other.close()

    @unittest.skipUnless(SSE_ENABLED, "服务没有开启 SSE")
    def test_sse_closed_after_logout(self):
        _, token = new_admin(self.tenant)
        stream = Stream(token)
        connected_id(self, stream)
        self.assertEqual(logout(token, self.tenant), ok(True))
        stream.conn.sock.settimeout(recheck_millis() / 1000 * 3 + 2)
        self.assertEqual(stream.next(), "event:close\ndata:" + compact({
            "reason": "TOKEN_INVALID", "reconnect": False, "message": "访问令牌已失效，请重新登录"}) + "\n\n")
        stream.expect_end(self)


if __name__ == "__main__":
    unittest.main()
