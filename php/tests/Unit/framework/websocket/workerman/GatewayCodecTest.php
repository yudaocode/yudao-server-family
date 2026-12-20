<?php

declare(strict_types=1);

namespace tests\Unit\framework\websocket\workerman;

use app\framework\sse\enums\SseCloseReason;
use app\framework\sse\SseEncoder;
use app\framework\websocket\message_bus\channel\PushMessage;
use app\framework\websocket\workerman\HttpHead;
use app\framework\websocket\workerman\RawHttp;
use PHPUnit\Framework\TestCase;

final class GatewayCodecTest extends TestCase
{
    public function testParseHead(): void
    {
        self::assertNull(HttpHead::parse("GET /infra/ws HTTP/1.1\r\nHost: x\r\n"));
        $parsed = HttpHead::parse("GET /infra/ws?token=a%20b&clientId=t&clientId=u HTTP/1.1\r\nHost: x\r\n"
            . "Connection: keep-alive\r\nconnection: Upgrade\r\nUpgrade:websocket \r\n\r\nrest");
        self::assertNotNull($parsed);
        [$head, $length] = $parsed;

        self::assertSame('GET', $head->method);
        self::assertSame('/infra/ws', $head->path);
        self::assertSame('keep-alive', $head->header('Connection'));
        self::assertSame('keep-alive,Upgrade', $head->headerAll('connection'));
        self::assertSame('websocket', $head->header('upgrade'));
        self::assertSame('', $head->header('Authorization'));
        self::assertSame('a b', $head->queryParams()->first('token'));
        self::assertSame('t,u', $head->queryParams()->optionalString('clientId'));
        self::assertSame('rest', substr("GET /infra/ws?token=a%20b&clientId=t&clientId=u HTTP/1.1\r\nHost: x\r\n"
            . "Connection: keep-alive\r\nconnection: Upgrade\r\nUpgrade:websocket \r\n\r\nrest", $length));
    }

    public function testRejectMalformedHead(): void
    {
        foreach (["get / HTTP/1.1\r\n\r\n", "GET / HTTP/2\r\n\r\n", "GET / HTTP/1.1\r\nBad Header\r\n\r\n", "GET x HTTP/1.1\r\n\r\n",
            str_repeat('a', HttpHead::MAX_BYTES + 1)] as $buffer) {
            try {
                HttpHead::parse($buffer);
                self::fail('应该拒绝：' . substr($buffer, 0, 20));
            } catch (\InvalidArgumentException) {
                self::addToAssertionCount(1);
            }
        }
    }

    public function testRawResponses(): void
    {
        self::assertSame("HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n", RawHttp::response(200, [], ''));
        self::assertSame(
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 48\r\nConnection: close\r\n\r\n"
            . '{"code":401,"data":null,"msg":"账号未登录"}',
            RawHttp::json(401, null, '账号未登录'),
        );
        self::assertSame("5\r\nhello\r\n", RawHttp::chunk('hello'));
        self::assertSame("0\r\n\r\n", RawHttp::lastChunk());
    }

    public function testSseFrames(): void
    {
        self::assertSame(
            "retry:5000\nevent:connected\ndata:{\"connectionId\":\"sse:1\",\"heartbeatInterval\":25000,\"retryInterval\":5000,\"serverTime\":7}\n\n",
            SseEncoder::connected('sse:1', 25000, 7),
        );
        self::assertSame(
            "event:demo-sse-test\nid:e1\ndata:{\"type\":\"demo-sse-test\",\"content\":\"{\\\"text\\\":\\\"a\\\\nb <&>\\\"}\",\"eventId\":\"e1\",\"timestamp\":9}\n\n",
            SseEncoder::message('demo-sse-test', '{"text":"a\nb <&>"}', 'e1', 9),
        );
        self::assertStringStartsWith("event:message\nid:e2\n", SseEncoder::message("\r\n", '{}', "e\n2", 1));
        self::assertSame(
            "event:close\ndata:{\"reason\":\"SHUTDOWN\",\"reconnect\":true,\"message\":\"服务端停机，请重连其它节点\"}\n\n",
            SseEncoder::close(SseCloseReason::SHUTDOWN),
        );
        self::assertSame(":ping 12\n\n", SseEncoder::heartbeat(12));
        self::assertFalse(SseCloseReason::TOKEN_INVALID->reconnect());
    }

    public function testPushMessageRoundTrip(): void
    {
        $message = PushMessage::create(PushMessage::TRANSPORT_SSE, 1, 2, null, 'demo-sse-test', '{"a":"字"}');
        self::assertMatchesRegularExpression('/^[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}$/', $message->eventId);
        self::assertEquals($message, PushMessage::fromJson($message->toJson()));

        foreach ([null, 1, '', '[]', '{"transport":"mq"}',
            '{"transport":"sse","tenantId":"1","userType":2,"userId":null,"type":"t","content":"{}","eventId":"e","timestamp":1}',
            '{"transport":"sse","tenantId":1,"userType":2,"userId":null,"type":"","content":"{}","eventId":"e","timestamp":1}',
        ] as $invalid) {
            self::assertNull(PushMessage::fromJson($invalid));
        }
    }
}
