"""WebSocket 发送（LocalWebSocketMessageSender、AbstractWebSocketMessageSender）。tenant_id 对应 Java 发送时
TenantContextHolder 的租户：非 None 时只投递给这个租户的会话，None 时不按租户过滤（系统级广播）。"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from app.framework.web.encoding import dumps
from app.framework.websocket.message_bus import Message, MessageBus
from app.framework.websocket.session import Session, SessionManager

logger = logging.getLogger(__name__)


def new_event_id() -> str:
    """hutool `IdUtil#fastSimpleUUID`：随机 UUID 去掉连字符的 32 位十六进制。"""
    return uuid.uuid4().hex


def _filter_tenant(sessions: list[Session], tenant_id: int | None) -> list[Session]:
    if tenant_id is None:
        return sessions
    return [session for session in sessions if session.tenant_id == tenant_id]


class WebSocketSender:
    def __init__(self, manager: SessionManager, bus: MessageBus | None = None) -> None:
        self.bus = bus
        self._manager = manager

    async def send(
        self, tenant_id: int | None, user_type: int, user_id: int, message_type: str, content: str | None
    ) -> str:
        """发给指定用户的全部会话（send(userType, userId, messageType, messageContent)），返回事件编号。"""
        return await self._send(tenant_id, None, user_type, user_id, message_type, content)

    async def send_to_user_type(
        self, tenant_id: int | None, user_type: int, message_type: str, content: str | None
    ) -> str:
        """发给指定用户类型的全部会话（send(userType, messageType, messageContent)）。"""
        return await self._send(tenant_id, None, user_type, None, message_type, content)

    async def send_to_session(
        self, tenant_id: int | None, session_id: str, message_type: str, content: str | None
    ) -> str:
        """发给指定会话（send(sessionId, messageType, messageContent)）：会话不属于 tenant_id 时不发，避免伪造的
        会话编号跨租户投递。"""
        return await self._send(tenant_id, session_id, None, None, message_type, content)

    async def send_object(
        self, tenant_id: int | None, user_type: int, user_id: int, message_type: str, content: Any
    ) -> str:
        """同 send，content 按 JsonUtils#toJsonString 序列化（WebSocketMessageSender#sendObject）。"""
        return await self.send(tenant_id, user_type, user_id, message_type, dumps(content).decode("utf-8"))

    async def send_object_to_user_type(
        self, tenant_id: int | None, user_type: int, message_type: str, content: Any
    ) -> str:
        """同 send_to_user_type，content 按 JSON 序列化。"""
        return await self.send_to_user_type(tenant_id, user_type, message_type, dumps(content).decode("utf-8"))

    async def _send(
        self,
        tenant_id: int | None,
        session_id: str | None,
        user_type: int | None,
        user_id: int | None,
        message_type: str,
        content: str | None,
    ) -> str:
        event_id, now = new_event_id(), time.time_ns() // 1_000_000
        message = Message(session_id, user_type, user_id, message_type, content, event_id, tenant_id, now)
        if self.bus:
            await self.bus.send(message)
        else:
            await self.receive(message)
        return event_id

    async def receive(self, message: Message) -> None:
        """doSend：信封 {type, content} 序列化一次，逐个会话发送；单个会话失败只记日志，不影响其它会话。"""
        event_id, message_type, content = message.event_id, message.message_type, message.content
        if message.target:
            session = self._manager.get(message.target)
            sessions = [session] if session else []
        elif message.user_type is None:
            return
        elif message.user_id is not None:
            sessions = self._manager.user_sessions(message.user_type, message.user_id)
        else:
            sessions = self._manager.type_sessions(message.user_type)
        sessions = _filter_tenant(sessions, message.tenant_id)
        if not sessions:
            logger.debug("WebSocket 消息未匹配到会话", extra={"messageType": message_type, "eventId": event_id})
            return
        payload = dumps({"type": message_type, "content": content}).decode("utf-8")
        for session in sessions:
            if session.closing:
                logger.error("WebSocket 会话已关闭", extra={"session": session.id, "messageType": message_type})
                continue
            try:
                await session.send_text(payload)
            except Exception as error:
                logger.error(
                    "WebSocket 消息发送失败",
                    extra={"session": session.id, "messageType": message_type, "errorType": type(error).__name__},
                )
                continue
            logger.debug(
                "WebSocket 消息发送成功",
                extra={"session": session.id, "messageType": message_type, "eventId": event_id},
            )
        return
