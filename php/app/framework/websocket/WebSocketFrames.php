<?php

declare(strict_types=1);

namespace app\framework\websocket;

/**
 * RFC 6455 服务端帧的编码：服务端发出的帧不带掩码、不分片。
 */
final class WebSocketFrames
{
    public const int OP_CONTINUATION = 0x0;
    public const int OP_TEXT = 0x1;
    public const int OP_BINARY = 0x2;
    public const int OP_CLOSE = 0x8;
    public const int OP_PING = 0x9;
    public const int OP_PONG = 0xA;

    /** 关闭原因的上限：控制帧负载最多 125 字节，减去 2 字节状态码。 */
    private const int MAX_CLOSE_REASON_BYTES = 123;

    public static function text(string $payload): string
    {
        return self::encode(self::OP_TEXT, $payload);
    }

    public static function close(int $code, string $reason = ''): string
    {
        if (strlen($reason) > self::MAX_CLOSE_REASON_BYTES) {
            $reason = mb_strcut($reason, 0, self::MAX_CLOSE_REASON_BYTES, 'UTF-8');
        }

        return self::encode(self::OP_CLOSE, pack('n', $code) . $reason);
    }

    public static function encode(int $opcode, string $payload): string
    {
        $length = strlen($payload);
        $head = chr(0x80 | $opcode);
        if ($length < 126) {
            $head .= chr($length);
        } elseif ($length < 0x10000) {
            $head .= chr(126) . pack('n', $length);
        } else {
            $head .= chr(127) . pack('J', $length);
        }

        return $head . $payload;
    }
}
