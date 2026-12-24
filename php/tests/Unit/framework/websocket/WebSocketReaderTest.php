<?php

declare(strict_types=1);

namespace tests\Unit\framework\websocket;

use app\framework\websocket\WebSocketFrames;
use app\framework\websocket\WebSocketHandshake;
use app\framework\websocket\WebSocketProtocolException;
use app\framework\websocket\WebSocketReader;
use PHPUnit\Framework\TestCase;

final class WebSocketReaderTest extends TestCase
{
    /**
     * 客户端帧：带掩码。
     */
    private static function clientFrame(int $opcode, string $payload, bool $fin = true, int $rsv = 0): string
    {
        $mask = "\x11\x22\x33\x44";
        $length = strlen($payload);
        $head = chr(($fin ? 0x80 : 0) | $rsv | $opcode);
        if ($length < 126) {
            $head .= chr(0x80 | $length);
        } elseif ($length < 0x10000) {
            $head .= chr(0x80 | 126) . pack('n', $length);
        } else {
            $head .= chr(0x80 | 127) . pack('J', $length);
        }
        $masked = $length === 0 ? '' : $payload ^ substr(str_repeat($mask, intdiv($length + 3, 4)), 0, $length);

        return $head . $mask . $masked;
    }

    public function testTextAcrossPartialReadsAndLengths(): void
    {
        $reader = new WebSocketReader(1 << 20);
        $long = str_repeat('字', 100);
        $huge = str_repeat('a', 70000);
        $bytes = self::clientFrame(WebSocketFrames::OP_TEXT, 'ping')
            . self::clientFrame(WebSocketFrames::OP_TEXT, $long)
            . self::clientFrame(WebSocketFrames::OP_TEXT, $huge);
        $messages = [];
        foreach (str_split($bytes, 7) as $piece) {
            array_push($messages, ...$reader->feed($piece));
        }

        self::assertSame([
            ['opcode' => WebSocketFrames::OP_TEXT, 'payload' => 'ping'],
            ['opcode' => WebSocketFrames::OP_TEXT, 'payload' => $long],
            ['opcode' => WebSocketFrames::OP_TEXT, 'payload' => $huge],
        ], $messages);
    }

    public function testFragmentsWithInterleavedPing(): void
    {
        $reader = new WebSocketReader(1024);
        $messages = $reader->feed(self::clientFrame(WebSocketFrames::OP_TEXT, 'he', false)
            . self::clientFrame(WebSocketFrames::OP_PING, 'p')
            . self::clientFrame(WebSocketFrames::OP_CONTINUATION, 'llo'));

        self::assertSame([
            ['opcode' => WebSocketFrames::OP_PING, 'payload' => 'p'],
            ['opcode' => WebSocketFrames::OP_TEXT, 'payload' => 'hello'],
        ], $messages);
    }

    public function testCloseStopsReading(): void
    {
        $reader = new WebSocketReader(1024);
        $messages = $reader->feed(self::clientFrame(WebSocketFrames::OP_CLOSE, pack('n', 1000)) . self::clientFrame(WebSocketFrames::OP_TEXT, 'x'));

        self::assertSame([['opcode' => WebSocketFrames::OP_CLOSE, 'payload' => pack('n', 1000)]], $messages);
    }

    /**
     * @return iterable<string, array{string, int}>
     */
    public static function violations(): iterable
    {
        yield 'unmasked' => ["\x81\x01a", 1002];
        yield 'reserved bit' => [self::clientFrame(WebSocketFrames::OP_TEXT, 'a', true, 0x40), 1002];
        yield 'unknown opcode' => [self::clientFrame(0x3, 'a'), 1002];
        yield 'fragmented control' => [self::clientFrame(WebSocketFrames::OP_PING, 'a', false), 1002];
        yield 'big control' => [self::clientFrame(WebSocketFrames::OP_PING, str_repeat('a', 126)), 1002];
        yield 'orphan continuation' => [self::clientFrame(WebSocketFrames::OP_CONTINUATION, 'a'), 1002];
        yield 'missing continuation' => [self::clientFrame(WebSocketFrames::OP_TEXT, 'a', false) . self::clientFrame(WebSocketFrames::OP_TEXT, 'b'), 1002];
        yield 'too big' => [self::clientFrame(WebSocketFrames::OP_TEXT, str_repeat('a', 65)), 1009];
        yield 'too big after fragments' => [self::clientFrame(WebSocketFrames::OP_TEXT, str_repeat('a', 40), false) . self::clientFrame(WebSocketFrames::OP_CONTINUATION, str_repeat('a', 40)), 1009];
        yield 'invalid utf-8' => [self::clientFrame(WebSocketFrames::OP_TEXT, "\xC3\x28"), 1007];
    }

    #[\PHPUnit\Framework\Attributes\DataProvider('violations')]
    public function testViolations(string $bytes, int $code): void
    {
        $reader = new WebSocketReader(64);
        try {
            $reader->feed($bytes);
            self::fail('应该违反协议');
        } catch (WebSocketProtocolException $e) {
            self::assertSame($code, $e->closeCode);
        }
    }

    public function testTextCharLimitAndReasons(): void
    {
        $reader = new WebSocketReader(1 << 20, 4);
        self::assertSame([['opcode' => WebSocketFrames::OP_TEXT, 'payload' => 'abcd']], $reader->feed(self::clientFrame(WebSocketFrames::OP_TEXT, 'abcd')));
        self::assertSame([['opcode' => WebSocketFrames::OP_TEXT, 'payload' => '字字字字']], $reader->feed(self::clientFrame(WebSocketFrames::OP_TEXT, '字字字字')));
        // 增补平面字符算两个码元：3 个是 6 个码元，超过 4
        foreach (['abcde', "\u{1F600}\u{1F600}\u{1F600}"] as $text) {
            try {
                (new WebSocketReader(1 << 20, 4))->feed(self::clientFrame(WebSocketFrames::OP_TEXT, $text));
                self::fail('应该超过字符上限');
            } catch (WebSocketProtocolException $e) {
                self::assertSame([1009, WebSocketReader::REASON_TEXT_TOO_BIG], [$e->closeCode, $e->getMessage()]);
            }
        }
        try {
            (new WebSocketReader(64, 4))->feed(self::clientFrame(WebSocketFrames::OP_TEXT, "\xff\xfe"));
            self::fail('应该是非法 UTF-8');
        } catch (WebSocketProtocolException $e) {
            self::assertSame([1007, WebSocketReader::REASON_INVALID_UTF8], [$e->closeCode, $e->getMessage()]);
        }
        // 二进制消息不受字符上限限制
        self::assertCount(1, (new WebSocketReader(64, 4))->feed(self::clientFrame(WebSocketFrames::OP_BINARY, 'abcdefgh')));
    }

    public function testServerFrames(): void
    {
        self::assertSame("\x81\x04pong", WebSocketFrames::text('pong'));
        self::assertSame("\x88\x0A\x0F\xA1REPLACED", WebSocketFrames::close(4001, 'REPLACED'));
        self::assertSame("\x81\x7E\x00\x7E" . str_repeat('a', 126), WebSocketFrames::text(str_repeat('a', 126)));
        self::assertSame("\x81\x7F" . pack('J', 65536), substr(WebSocketFrames::text(str_repeat('a', 65536)), 0, 10));
        // 原因截到 123 字节，不截断多字节字符
        self::assertSame(2 + 123, strlen(substr(WebSocketFrames::close(1000, str_repeat('a', 200)), 2)));
        self::assertTrue(mb_check_encoding(substr(WebSocketFrames::close(1000, str_repeat('字', 50)), 4), 'UTF-8'));
    }

    public function testHandshakeOrder(): void
    {
        $key = 'dGhlIHNhbXBsZSBub25jZQ==';
        self::assertSame([405, ['Allow' => 'GET,CONNECT'], ''], WebSocketHandshake::reject('POST', 'h2c', 'keep-alive', '8', ''));
        self::assertSame([400, [], 'Can "Upgrade" only to "WebSocket".'], WebSocketHandshake::reject('GET', 'h2c', 'keep-alive', '8', ''));
        self::assertSame([400, [], '"Connection" must be "upgrade".'], WebSocketHandshake::reject('GET', 'WebSocket', 'keep-alive', '8', ''));
        self::assertSame([400, [], ''], WebSocketHandshake::reject('GET', 'websocket', 'keep-alive, Upgrade', '8', ''));
        self::assertSame([426, ['Sec-WebSocket-Version' => '13'], ''], WebSocketHandshake::reject('GET', 'websocket', 'keep-alive, Upgrade', '8', $key));
        self::assertSame([400, [], ''], WebSocketHandshake::reject('GET', 'websocket', 'Upgrade', '13', ''));
        self::assertNull(WebSocketHandshake::reject('GET', 'websocket', 'Upgrade', '13', $key));
        // RFC 6455 第 1.3 节的示例
        self::assertSame('s3pPLMBiTxaQ9kYGzzhZRbK+xOo=', WebSocketHandshake::accept($key));
    }
}
