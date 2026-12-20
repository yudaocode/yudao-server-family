"""SSE 连接的关闭原因，对应 Java SseCloseReasonEnum。"""

from __future__ import annotations

from dataclasses import dataclass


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
