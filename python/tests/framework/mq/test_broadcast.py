"""9be291b8 的 RedisWebSocketMessage、RedisSseMessage 与 Spring 消息头。"""

import pytest

from app.framework.mq.broadcast import SenderConfig
from app.framework.websocket.message_bus import Message, MessageBus


def bus(kind: str, sse: bool) -> MessageBus:
    domain = "sse" if sse else "websocket"
    return MessageBus(SenderConfig.read({f"YUDAO_{domain.upper()}_SENDER_TYPE": kind}, domain), sse)


@pytest.mark.parametrize("kind", ["redis", "kafka", "rabbitmq", "rocketmq"])
@pytest.mark.parametrize("sse", [False, True])
async def test_wire(kind: str, sse: bool) -> None:
    sender = bus(kind, sse)
    message = Message(None, 2, 9007199254740993, "notice-push", '{"id":1}', "e1", 1, 1700000000000)

    async def publish(body: bytes, headers: dict[str, str]) -> None:
        target = "connectionId" if sse else "sessionId"
        plain = (
            '{"' + target + '":null,"userType":2,"userId":"9007199254740993","messageType":"notice-push",'
            r'"messageContent":"{\"id\":1}","eventId":"e1","tenantId":1,"timestamp":1700000000000}'
        )
        if kind == "redis":
            plain = '{"headers":{"tenant-id":"1"},' + ('"message":' + plain + "}" if sse else plain[1:])
        assert body.decode() == plain
        assert sender.decode(body, None) == message
        assert headers["tenant-id"] == "1"
        if kind in ("kafka", "rabbitmq"):
            assert headers["__TypeId__"].endswith("SseMessage" if sse else "WebSocketMessage")

    sender.publish = publish
    await sender.send(message)


def test_tenant_header_only_used_for_websocket() -> None:
    body = '{"userType":"2","userId":"1"}'
    assert bus("redis", False).decode('{"headers":{"tenant-id":"5"}}', None).tenant_id == 5
    assert bus("kafka", False).decode(body, b"6").tenant_id == 6
    assert bus("kafka", True).decode(body, b"6").tenant_id is None
    assert bus("rabbitmq", False).decode('{"tenantId":7}', "6").tenant_id == 7
    with pytest.raises(ValueError):
        bus("kafka", False).decode(body, "invalid")
    with pytest.raises(ValueError):
        bus("redis", True).decode(body, None)
    with pytest.raises(ValueError):
        bus("kafka", False).decode('{"userId":true}', None)


def test_sender_options() -> None:
    assert SenderConfig.read({}, "sse").kind == "local"
    assert SenderConfig.read({"YUDAO_SSE_SENDER_TYPE": "KaFkA"}, "sse").kind == "kafka"
    assert SenderConfig.read({"YUDAO_SSE_SENDER_TOPIC": "my-sse"}, "sse").topic == "my-sse"
    with pytest.raises(ValueError):
        SenderConfig.read({"YUDAO_SSE_SENDER_TYPE": "bad"}, "sse")
