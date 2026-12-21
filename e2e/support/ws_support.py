"""E2E 用的最小 WebSocket 客户端（RFC 6455，只用标准库）：握手、发送带掩码的帧、读取文本与关闭帧，以及 WebSocket、SSE
用例共用的小工具（服务配置的时长解析、现场创建管理员并取令牌）。

只连接 E2E_BASE_URL 指向的本轮服务；不做扩展协商，不分片发送。
"""

import base64
import os
import re
import socket
import struct
import time
import urllib.parse

from e2e_support import create_admin, env, server_bool, server_env
from test_auth_login import login, tenant_headers
from test_system_admin import tag

OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x1, 0x2, 0x8, 0x9, 0xA

_DURATION_UNITS = {"ms": 1, "s": 1000, "m": 60_000, "h": 3_600_000}


def duration_millis(name, default_millis):
    """--server-env 里时长配置的毫秒数（写法同 nodejs/src/config.ts：毫秒整数，或 25s、500ms、1m30s 这样的组合）；
    未设置或为空时取 default_millis。"""
    raw = server_env().get(name, "")
    if raw == "":
        return default_millis
    if raw.isdigit():
        return int(raw)
    if re.fullmatch(r"(\d+(ms|s|m|h))+", raw):
        return sum(int(number) * _DURATION_UNITS[unit] for number, unit in re.findall(r"(\d+)(ms|s|m|h)", raw))
    raise RuntimeError(f"用例不认识的时长写法：{name}={raw}")


def websocket_enabled():
    """服务是否开启 WebSocket（YUDAO_WEBSOCKET_ENABLE，默认开启）。"""
    return server_bool("YUDAO_WEBSOCKET_ENABLE", True)


def credential_check_millis():
    """WebSocket 复核会话凭据的间隔（YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL，默认 25s）。"""
    return duration_millis("YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL", 25_000)


class HandshakeRejected(Exception):
    """服务没有升级：status、headers、body 是 HTTP 响应。"""

    def __init__(self, status, headers, body):
        super().__init__(f"HTTP {status}")
        self.status, self.headers, self.body = status, headers, body


class Closed(Exception):
    """收到关闭帧：code、reason。连接已断开且没有关闭帧时 code 为 None。"""

    def __init__(self, code, reason):
        super().__init__(f"close {code} {reason!r}")
        self.code, self.reason = code, reason


def raw_http(method, path, headers, base_url=None):
    """发一个不带请求体的原始 HTTP/1.1 请求，返回 (状态, 响应头 dict（小写键）, 响应体, 连接)。

    状态是 101 时连接保持打开交给调用方，其余情况读完响应体后关闭。"""
    url = urllib.parse.urlsplit(base_url or env("E2E_BASE_URL"))
    sock = socket.create_connection((url.hostname, url.port), timeout=10)
    lines = [f"{method} {path} HTTP/1.1", f"Host: {url.hostname}:{url.port}"]
    lines += [f"{name}: {value}" for name, value in headers.items()]
    sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"))
    conn = _Socket(sock)
    head = conn.read_until(b"\r\n\r\n").decode("latin-1").split("\r\n")
    status = int(head[0].split(" ")[1])
    response_headers = {}
    for line in head[1:]:
        if line:
            name, _, value = line.partition(":")
            response_headers.setdefault(name.strip().lower(), value.strip())
    if status == 101:
        return status, response_headers, b"", conn
    body = b""
    if method != "HEAD":
        if response_headers.get("transfer-encoding", "").lower() == "chunked":
            body = _read_chunked(conn)
        else:
            body = conn.read_exact(int(response_headers.get("content-length", "0")))
    sock.close()
    return status, response_headers, body, None


def _read_chunked(conn):
    body = b""
    while True:
        size = int(conn.read_until(b"\r\n").strip().split(b";")[0], 16)
        if size == 0:
            conn.read_until(b"\r\n")
            return body
        body += conn.read_exact(size)
        conn.read_exact(2)


class _Socket:
    """按需从 socket 读取的缓冲（不用 makefile：它在一次超时之后就不能再读）。"""

    def __init__(self, sock):
        self.sock, self.buffer = sock, b""

    def _fill(self):
        data = self.sock.recv(65536)
        if not data:
            raise Closed(None, "")
        self.buffer += data

    def read_exact(self, n):
        while len(self.buffer) < n:
            self._fill()
        data, self.buffer = self.buffer[:n], self.buffer[n:]
        return data

    def read_until(self, marker):
        while marker not in self.buffer:
            self._fill()
        index = self.buffer.index(marker) + len(marker)
        data, self.buffer = self.buffer[:index], self.buffer[index:]
        return data


class Client:
    """已升级的连接。"""

    def __init__(self, path, headers=None):
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request_headers = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": key,
                           "Sec-WebSocket-Version": "13", **(headers or {})}
        status, response_headers, body, conn = raw_http("GET", path, request_headers)
        if status != 101:
            raise HandshakeRejected(status, response_headers, body)
        self.headers = response_headers
        self.conn = conn

    def send(self, payload, opcode=OP_TEXT):
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        mask = os.urandom(4)
        header = bytes([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header += bytes([0x80 | length])
        elif length < 1 << 16:
            header += bytes([0x80 | 126]) + struct.pack("!H", length)
        else:
            header += bytes([0x80 | 127]) + struct.pack("!Q", length)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.conn.sock.sendall(header + mask + masked)

    def recv(self, timeout=5):
        """下一条文本或二进制消息（自动回 pong）；收到关闭帧时回关闭帧并抛 Closed。超时抛 socket.timeout。"""
        # 控制帧不能重置业务消息或关闭帧的总等待时间。
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout("等待 WebSocket 消息或关闭帧超时")
            self.conn.sock.settimeout(remaining)
            if not self.conn.buffer:
                self.conn._fill()  # 超时只会发生在一帧开始之前，不会读到半帧
            first, second = self.conn.read_exact(2)
            opcode = first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self.conn.read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self.conn.read_exact(8))[0]
            payload = self.conn.read_exact(length)
            if opcode == OP_PING:
                self.send(payload, OP_PONG)
            elif opcode == OP_CLOSE:
                code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else None
                try:
                    self.send(payload[:2], OP_CLOSE)
                except OSError:
                    pass
                self.close()
                raise Closed(code, payload[2:].decode("utf-8"))
            elif opcode in (OP_TEXT, OP_BINARY):
                return payload.decode("utf-8") if opcode == OP_TEXT else payload

    def recv_none(self, wait=0.5):
        """wait 秒内没有消息（连接保持）。"""
        try:
            message = self.recv(timeout=wait)
        except socket.timeout:
            return True
        raise AssertionError(f"不应收到消息: {message!r}")

    def close(self):
        try:
            self.conn.sock.close()
        except OSError:
            pass


def tokens(tenant_id, username, password):
    """登录，返回 (访问令牌, 刷新令牌)。"""
    body = login(username, password, headers=tenant_headers(tenant_id))
    assert body["code"] == 0, body
    return body["data"]["accessToken"], body["data"]["refreshToken"]


def connect(token, **query):
    """以 token 参数连接 /infra/ws。"""
    return Client("/infra/ws?" + urllib.parse.urlencode({"token": token, **query}))


def new_admin(tenant_id, prefix="e2ews"):
    """在租户下现场创建超级管理员，返回 (用户编号, 访问令牌, 刷新令牌)。"""
    username, password = prefix + tag(), "Pw" + tag()
    user_id = create_admin(tenant_id, username, password)
    access, refresh = tokens(tenant_id, username, password)
    return user_id, access, refresh
