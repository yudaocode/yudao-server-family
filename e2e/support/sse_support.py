"""SSE 连接、事件读取与关闭。"""

import http.client
import json
import time
import urllib.parse

from e2e_support import env, request
from test_auth_login import bearer


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Stream:
    """一条 SSE 响应，按空行切出事件原文（读取超时 10 秒，正常流程不会触发）。"""

    def __init__(self, token=None, query=None, headers=None, method="GET"):
        url = urllib.parse.urlsplit(env("E2E_BASE_URL"))
        self.conn = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
        path = "/infra/sse/connect"
        if query:
            path += "?" + urllib.parse.urlencode(query, doseq=True)
        all_headers = dict(headers or {})
        if token:
            all_headers["Authorization"] = "Bearer " + token
        self.conn.request(method, path, headers=all_headers)
        self.response = self.conn.getresponse()
        self.status = self.response.status
        self.headers = {name.lower(): value for name, value in self.response.getheaders()}

    def body(self):
        data = self.response.read()
        self.close()
        return data

    def next(self, timeout=10):
        """下一个事件；跳过心跳注释（心跳间隔调短时随时可能插入）。"""
        # 心跳会不断重置套接字读取超时，业务事件还需要独立的等待上限。
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.conn.sock:
                self.conn.sock.settimeout(max(0.01, deadline - time.monotonic()))
            frame = self.next_raw()
            if not frame.startswith(":"):
                return frame
        self.close()
        raise TimeoutError(f"SSE 只收到心跳，{timeout:g} 秒内没有收到业务事件")

    def next_raw(self):
        lines = []
        while True:
            line = self.response.readline()
            if not line:
                raise EOFError("流已结束：" + repr(b"".join(lines)))
            lines.append(line)
            if line == b"\n":
                return b"".join(lines).decode("utf-8")

    def expect_end(self, case):
        case.assertEqual(self.response.readline(), b"")
        self.close()

    def close(self):
        self.conn.close()


def data_of(frame):
    for line in frame.split("\n"):
        if line.startswith("data:"):
            return json.loads(line[len("data:"):])
    raise AssertionError("事件没有 data：" + repr(frame))


def close_connection(token, connection_id=None, tenant_id=None):
    path = "/infra/sse/close"
    if connection_id is not None:
        path += "?" + urllib.parse.urlencode({"connectionId": connection_id})
    return request("POST", path, headers=bearer(token, tenant_id))
