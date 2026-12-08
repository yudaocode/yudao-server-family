"""SSE 帧的写法（SseEventEncoder 与 Spring 6.2.19 `SseEmitter.SseEventBuilderImpl`）：字段依次写成 `名称:值\\n`，
注释为 `:文本\\n`，末尾再加一个 `\\n`。data 都是单行 JSON（字符串里的换行已转义），所以只有一行 `data:`。"""

from __future__ import annotations

import unicodedata
import uuid
from dataclasses import dataclass

from app.framework.web.encoding import dumps

EVENT_CONNECTED = "connected"
EVENT_CLOSE = "close"
EVENT_DEFAULT = "message"


@dataclass(frozen=True, slots=True)
class CloseReason:
    """SseCloseReasonEnum：关闭事件里的原因、是否建议重连与说明。"""

    name: str
    reconnect: bool
    description: str


REASON_REPLACED = CloseReason("REPLACED", False, "同一客户端重新连接，旧连接被替换")
REASON_CLIENT_CLOSE = CloseReason("CLIENT_CLOSE", False, "客户端主动关闭")
REASON_SHUTDOWN = CloseReason("SHUTDOWN", True, "服务端停机，请重连其它节点")
REASON_TOKEN_INVALID = CloseReason("TOKEN_INVALID", False, "访问令牌已失效，请重新登录")


@dataclass(frozen=True, slots=True)
class SseMessage:
    """SseMessage：connection_id 非空时只发这条连接；否则按用户类型、用户编号与租户匹配。"""

    connection_id: str
    user_type: int | None
    user_id: int | None
    message_type: str | None
    content: str | None
    event_id: str
    tenant_id: int | None
    timestamp: int


def random_hex() -> str:
    """hutool `IdUtil#fastSimpleUUID`：随机 UUID（版本 4）去掉连字符。"""
    return uuid.uuid4().hex


def encode_message(message: SseMessage) -> bytes:
    """SseEventEncoder#encodeMessage：event 为去掉 CR/LF 后的消息类型（空白时为 message），id 为事件编号，
    data 为 {type, content, eventId, timestamp}。"""
    data = dumps(
        {
            "type": message.message_type,
            "content": message.content,
            "eventId": message.event_id,
            "timestamp": message.timestamp,
        }
    ).decode("utf-8")
    name = EVENT_DEFAULT
    if message.message_type is not None:
        sanitized = sanitize_field(message.message_type)
        if not is_blank(sanitized):
            name = sanitized
    text = "event:" + name + "\n"
    event_id = sanitize_field(message.event_id)
    if event_id:
        text += "id:" + event_id + "\n"
    return (text + "data:" + data + "\n\n").encode("utf-8")


def encode_connected(connection_id: str, heartbeat_millis: int, retry_millis: int, server_time: int) -> bytes:
    """SseEventEncoder#encodeConnected：先写 retry，再写 connected 事件，data 为
    {connectionId, heartbeatInterval, retryInterval, serverTime}（毫秒）。"""
    data = dumps(
        {
            "connectionId": connection_id,
            "heartbeatInterval": heartbeat_millis,
            "retryInterval": retry_millis,
            "serverTime": server_time,
        }
    ).decode("utf-8")
    return f"retry:{retry_millis}\nevent:{EVENT_CONNECTED}\ndata:{data}\n\n".encode()


def encode_close(reason: CloseReason) -> bytes:
    """SseEventEncoder#encodeClose：data 为 {reason, reconnect, message}。"""
    data = dumps({"reason": reason.name, "reconnect": reason.reconnect, "message": reason.description}).decode("utf-8")
    return f"event:{EVENT_CLOSE}\ndata:{data}\n\n".encode()


def encode_heartbeat(now_millis: int) -> bytes:
    """SseEventEncoder#encodeHeartbeat：注释行 `:ping {毫秒}`。"""
    return f":ping {now_millis}\n\n".encode()


def sanitize_field(value: str) -> str:
    """去掉 CR、LF（SseEventEncoder#sanitizeField）。"""
    return value.replace("\r", "").replace("\n", "")


_BLANK_EXTRA = frozenset((0xFEFF, 0x202A, 0x0000, 0x3164, 0x2800, 0x180E))


def is_blank_char(c: str) -> bool:
    """hutool `CharUtil#isBlankChar`：`Character#isWhitespace` 或 `isSpaceChar`，另加几个不可见字符。"""
    code = ord(c)
    if unicodedata.category(c) in ("Zs", "Zl", "Zp"):
        return True
    if 0x09 <= code <= 0x0D or 0x1C <= code <= 0x1F:
        return True
    return code in _BLANK_EXTRA


def is_blank(value: str) -> bool:
    """hutool `StrUtil#isBlank`：全部是空白字符（含空串）。"""
    return all(is_blank_char(c) for c in value)
