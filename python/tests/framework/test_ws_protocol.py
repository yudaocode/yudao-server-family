"""TomcatWSProtocol：文本帧不是合法 UTF-8 时回 1007 关闭帧与 Tomcat 的原因（公共 E2E test_invalid_utf8_closes），
合法文本照常交给应用。真实 Uvicorn 监听 127.0.0.1 的随机端口，原始套接字收发帧。"""

from __future__ import annotations

import asyncio
import base64
import os
import socket
import struct

import uvicorn
from starlette.applications import Starlette
from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from app.framework.websocket.handler import REASON_INVALID_UTF8, TomcatWSProtocol


async def _echo(websocket: WebSocket) -> None:
    await websocket.accept()
    try:
        while True:
            await websocket.send_text(await websocket.receive_text())
    except WebSocketDisconnect:
        pass


def _frame(opcode: int, payload: bytes) -> bytes:
    mask = os.urandom(4)
    masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return struct.pack("!BB", 0x80 | opcode, 0x80 | len(payload)) + mask + masked


def _read_frame(sock: socket.socket) -> tuple[int, bytes]:
    def exact(size: int) -> bytes:
        data = b""
        while len(data) < size:
            chunk = sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError("连接已关闭")
            data += chunk
        return data

    first, second = exact(2)
    return first & 0x0F, exact(second & 0x7F)


def _client(port: int) -> list[tuple[int, bytes]]:
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall(
            (
                f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            head += sock.recv(1)
        assert head.startswith(b"HTTP/1.1 101"), head
        sock.sendall(_frame(0x1, "你好".encode()))
        frames = [_read_frame(sock)]
        sock.sendall(_frame(0x1, b"\xff\xfe"))
        frames.append(_read_frame(sock))
        return frames
    finally:
        sock.close()


async def test_invalid_utf8_text_closes_with_1007() -> None:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    sock.setblocking(False)
    port = sock.getsockname()[1]
    config = uvicorn.Config(
        Starlette(routes=[WebSocketRoute("/ws", _echo)]),
        ws=TomcatWSProtocol,
        lifespan="off",
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        # 套接字已在监听，连接先进入积压队列，服务启动后即被受理，无需轮询 started。
        frames = await asyncio.to_thread(_client, port)
    finally:
        server.should_exit = True
        await task
        sock.close()
    assert frames[0] == (0x1, "你好".encode())
    opcode, payload = frames[1]
    assert opcode == 0x8
    assert (struct.unpack("!H", payload[:2])[0], payload[2:].decode()) == (1007, REASON_INVALID_UTF8)
