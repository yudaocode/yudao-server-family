"""SSE 发送（LocalSseMessageSender、SseMessageSender）。tenant_id 对应 Java 发送时 TenantContextHolder 的租户：
非 None 时只投递给这个租户的连接，None 时不按租户过滤。"""

from __future__ import annotations

import logging
from typing import Any

from app.framework.sse.encoder import SseMessage, encode_message, random_hex
from app.framework.sse.manager import Connection, Manager, SendResult, now_millis
from app.framework.web.encoding import dumps
from app.framework.websocket.message_bus import Message, MessageBus

logger = logging.getLogger(__name__)


class SseSender:
    def __init__(
        self, manager: Manager, send_timeout: float, max_send_failures: int, bus: MessageBus | None = None
    ) -> None:
        self.bus = bus
        self._manager = manager
        self._send_timeout = send_timeout
        self._max_send_failures = max_send_failures

    async def send(
        self,
        tenant_id: int | None,
        connection_id: str,
        user_type: int | None,
        user_id: int | None,
        message_type: str,
        content: str | None,
    ) -> str:
        """send(connectionId, userType, userId, messageType, messageContent)：connection_id 非空时只发这条连接；
        否则 user_type、user_id 都有时发给该用户，只有 user_type 时发给该类型的全部用户；返回事件编号。"""
        event_id = random_hex()
        message = SseMessage(
            connection_id=connection_id,
            user_type=user_type,
            user_id=user_id,
            message_type=message_type,
            content=content,
            event_id=event_id,
            tenant_id=tenant_id,
            timestamp=now_millis(),
        )
        if self.bus:
            await self.bus.send(
                Message(
                    connection_id or None,
                    user_type,
                    user_id,
                    message_type,
                    content,
                    message.event_id,
                    tenant_id,
                    message.timestamp,
                )
            )
        else:
            await self._deliver(message)
        return event_id

    async def send_object_to_user_type(
        self, tenant_id: int | None, user_type: int, message_type: str, content: Any
    ) -> str:
        """sendObject(userType, messageType, messageContent)：content 按 JsonUtils#toJsonString 序列化。"""
        text = dumps(content).decode("utf-8")
        return await self.send(tenant_id, "", user_type, None, message_type, text)

    async def receive(self, message: Message) -> None:
        await self._deliver(
            SseMessage(
                message.target or "",
                message.user_type,
                message.user_id,
                message.message_type,
                message.content,
                message.event_id,
                message.tenant_id,
                message.timestamp,
            )
        )

    async def _deliver(self, message: SseMessage) -> None:
        connections = self._connections_of(message)
        if not connections:
            logger.debug(
                "SSE 消息未匹配到连接",
                extra={"connection": message.connection_id, "messageType": message.message_type},
            )
            return
        frame = encode_message(message)
        for connection in connections:
            await self._send_to(connection, frame, message)

    async def _send_to(self, connection: Connection, frame: bytes, message: SseMessage) -> None:
        """SseMessageSender#doSend：写出失败直接移除连接；等锁超时跳过，连续失败达到上限时移除。"""
        result = await connection.send(frame, self._send_timeout)
        extra = {"connection": connection.id, "eventId": message.event_id}
        if result is SendResult.SUCCESS:
            logger.info("SSE 发送消息成功", extra={**extra, "messageType": message.message_type})
        elif result is SendResult.FAILED:
            logger.warning("SSE 发送消息失败，移除连接", extra=extra)
            self._manager.abort(connection)
        else:
            logger.warning("SSE 等待发送锁超时，跳过消息", extra={**extra, "failures": connection.failures})
            if connection.failures >= self._max_send_failures:
                self._manager.abort(connection)

    def _connections_of(self, message: SseMessage) -> list[Connection]:
        """SseMessageSender#getConnectionList：指定连接时连接不属于消息租户则不投递。"""
        if message.connection_id:
            connection = self._manager.get(message.connection_id)
            if connection is None:
                return []
            if message.tenant_id is not None and message.tenant_id != connection.tenant_id:
                logger.warning(
                    "SSE 连接租户与消息租户不匹配，忽略投递",
                    extra={"connection": connection.id, "tenantId": connection.tenant_id},
                )
                return []
            return [connection]
        if message.user_type is not None and message.user_id is not None:
            return self._manager.user_connections(message.tenant_id, message.user_type, message.user_id)
        if message.user_type is not None:
            return self._manager.type_connections(message.tenant_id, message.user_type)
        return []
