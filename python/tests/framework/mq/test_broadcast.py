"""9be291b8 的 RedisWebSocketMessage、RedisSseMessage 与 Spring 消息头。"""

import pytest

from app.framework.mq.broadcast import SenderConfig
from app.framework.sse.encoder import SseMessage, encode_message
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


@pytest.mark.parametrize("kind", ["redis", "kafka", "rabbitmq", "rocketmq"])
def test_missing_fields_stay_null(kind: str) -> None:
    """跨实例收到缺字段的报文：Java 反序列化后是 null，SSE 照样把 null 写给前端，不写 id 行。"""
    body = '{"userType":2,"messageType":"demo","messageContent":"c"}'
    message = bus(kind, True).decode('{"message":' + body + "}" if kind == "redis" else body, None)
    assert (message.event_id, message.timestamp) == (None, None)
    frame = SseMessage(
        "", message.user_type, None, message.message_type, message.content, message.event_id, None, message.timestamp
    )
    assert encode_message(frame).decode() == (
        'event:demo\ndata:{"type":"demo","content":"c","eventId":null,"timestamp":null}\n\n'
    )
    websocket = bus(kind, False).decode(body, None)
    assert (websocket.event_id, websocket.timestamp) == (None, None)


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


@pytest.mark.parametrize("sse", [False, True])
@pytest.mark.parametrize("tenant", ["null", "7"])
def test_invalid_tenant_header_is_not_delivered(sse: bool, tenant: str) -> None:
    """租户头先于报文解析：不合法时两种协议都不投递，报文自带 tenantId 也一样。"""
    body = '{"userType":2,"userId":1,"tenantId":' + tenant + "}"

    def redis(headers: str) -> Message:
        payload = '{"headers":' + headers + "," + ('"message":' + body + "}" if sse else body[1:])
        return bus("redis", sse).decode(payload, None)

    invalid = ['"oops"', '" 5"', '"5.0"', '"9223372036854775808"', "true", "{}"]
    for headers in ["null", "[]", *('{"tenant-id":' + value + "}" for value in invalid)]:
        with pytest.raises(ValueError):
            redis(headers)
    # Redis 的拦截器忽略空串和 null
    expected = None if tenant == "null" else 7
    for headers in ("{}", '{"tenant-id":""}', '{"tenant-id":null}'):
        assert redis(headers).tenant_id == expected

    for kind in ("kafka", "rabbitmq"):
        for header in ("oops", b"oops", " 5", "", b"", b"\xff", "9223372036854775808"):
            with pytest.raises(ValueError):
                bus(kind, sse).decode(body, header)
        assert bus(kind, sse).decode(body, None).tenant_id == expected
        # 合法的头只在 WebSocket 报文没有 tenantId 时使用
        used = 5 if not sse and tenant == "null" else expected
        for header in ("5", "+5", b"5"):
            assert bus(kind, sse).decode(body, header).tenant_id == used


def test_numeric_zero_tenant_header_is_not_broadcast() -> None:
    """租户头写成数字 0 时是 0 号租户，不能当成没有租户而发给所有租户。"""
    assert bus("redis", False).decode('{"headers":{"tenant-id":0},"userType":2}', None).tenant_id == 0


def test_sender_options() -> None:
    assert SenderConfig.read({}, "sse").kind == "local"
    assert SenderConfig.read({"YUDAO_SSE_SENDER_TYPE": "KaFkA"}, "sse").kind == "kafka"
    assert SenderConfig.read({"YUDAO_SSE_SENDER_TOPIC": "my-sse"}, "sse").topic == "my-sse"
    with pytest.raises(ValueError):
        SenderConfig.read({"YUDAO_SSE_SENDER_TYPE": "bad"}, "sse")
