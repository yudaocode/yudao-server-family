"""WebSocket 与 SSE 共用的 Java 广播报文。Redis 的 SSE 多一层 message。"""

import json
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any

from redis.asyncio import Redis

from app.framework.mq.broadcast import Publish, SenderConfig, subscribe
from app.framework.web.encoding import dumps

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Message:
    target: str | None
    user_type: int | None
    user_id: int | None
    message_type: str | None
    content: str | None
    event_id: str | None
    tenant_id: int | None
    timestamp: int | None


def _number(value: object, bits: int = 64) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value):
        value = int(value)
    limit = 1 << (bits - 1)
    if type(value) is not int or not -limit <= value < limit:
        raise ValueError("编号格式错误")
    return value


def _text(value: Any) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError("字段不是字符串")
    return value


class MessageBus:
    def __init__(self, config: SenderConfig, sse: bool) -> None:
        self.config = config
        self.sse = sse
        self.target = "connectionId" if sse else "sessionId"
        self.publish: Publish | None = None

    async def start(self, stack: AsyncExitStack, redis: Redis, deliver: Callable[[Message], Awaitable[None]]) -> None:
        async def receive(payload: str | bytes, tenant: str | bytes | None) -> None:
            try:
                message = self.decode(payload, tenant)
            except (ValueError, TypeError, RecursionError) as exc:
                logger.warning("丢弃无效的推送报文：%s", type(exc).__name__)
                return
            await deliver(message)

        channel = "RedisSseMessage" if self.sse else "RedisWebSocketMessage"
        self.publish = await subscribe(stack, redis, channel, self.config, receive)

    def _check_tenant_header(self, body: Any, tenant: str | bytes | None) -> None:
        """Java 在消费之前解析租户头，不合法就不投递，报文自带 tenantId 也一样。Redis 的拦截器忽略空串；Kafka、RabbitMQ
        走 Spring 的监听方法，空串同样报错。RocketMQ 客户端吞掉钩子的异常，报文自带 tenantId 时照常投递；没有时 Java
        按没有租户发给所有租户，这里由 `decode` 解析这个头，不合法就丢弃（有意不放宽租户隔离）。"""
        if self.config.kind == "redis":
            headers = body.get("headers", {}) if isinstance(body, dict) else None
            if not isinstance(headers, dict):
                raise ValueError("无效的消息头")
            _number(headers.get("tenant-id"))
        elif self.config.kind in ("kafka", "rabbitmq") and tenant is not None:
            if not tenant:
                raise ValueError("租户头是空串")
            _number(tenant.decode() if isinstance(tenant, bytes) else tenant)

    def decode(self, payload: str | bytes, tenant: str | bytes | None) -> Message:
        body = json.loads(payload)
        self._check_tenant_header(body, tenant)
        if self.sse and self.config.kind == "redis" and isinstance(body, dict):
            body = body.get("message")
        if not isinstance(body, dict):
            raise ValueError("缺少消息")
        tenant_id = _number(body.get("tenantId"))
        if not self.sse and tenant_id is None:
            headers = body.get("headers")
            if headers is not None and not isinstance(headers, dict):
                raise ValueError("无效的消息头")
            header = (headers or {}).get("tenant-id")
            if header is None or header == "":
                header = tenant
            tenant_id = _number(header.decode() if isinstance(header, bytes) else header)
        return Message(
            _text(body.get(self.target)),
            _number(body.get("userType"), 32),
            _number(body.get("userId")),
            _text(body.get("messageType")),
            _text(body.get("messageContent")),
            _text(body.get("eventId")),
            tenant_id,
            _number(body.get("timestamp")),
        )

    async def send(self, message: Message) -> None:
        headers = {} if message.tenant_id is None else {"tenant-id": str(message.tenant_id)}
        body: dict[str, Any] = {
            self.target: message.target,
            "userType": message.user_type,
            "userId": message.user_id,
            "messageType": message.message_type,
            "messageContent": message.content,
            "eventId": message.event_id,
            "tenantId": message.tenant_id,
            "timestamp": message.timestamp,
        }
        if self.config.kind == "redis":
            body = {"headers": headers, **({"message": body} if self.sse else body)}
        elif self.config.kind in ("kafka", "rabbitmq"):
            sender = "Kafka" if self.config.kind == "kafka" else "RabbitMQ"
            domain = (
                "sse.core.message.SseMessage"
                if self.sse
                else f"websocket.core.sender.{self.config.kind}.{sender}WebSocketMessage"
            )
            headers["__TypeId__"] = "cn.iocoder.yudao.framework." + domain
        if self.publish is None:
            raise RuntimeError("推送总线尚未启动")
        await self.publish(dumps(body), headers)
