<?php

declare(strict_types=1);

namespace app\framework\websocket;

/**
 * 一条 WebSocket 连接的入站解析（RFC 6455）：累积 TCP 数据，解出完整的帧，把分片的文本、二进制消息拼成整条。
 *
 * 违反协议时抛 WebSocketProtocolException：保留位非 0、未知操作码、客户端帧没有掩码、控制帧分片或超过 125 字节、
 * 分片顺序错误按 1002；消息超过字节上限按 1009；文本不是合法 UTF-8 按 1007，文本超过字符上限按 1009，两者的原因照 Tomcat
 * 10.1 WsFrameBase（Java 9be291b8 实跑，共用 E2E test_infra_websocket）。
 */
final class WebSocketReader
{
    private string $buffer = '';
    private ?int $fragmentOpcode = null;
    private string $fragments = '';

    /** Tomcat 的 wsFrame.invalidUtf8 */
    public const string REASON_INVALID_UTF8 = 'A WebSocket text frame was received that could not be decoded to UTF-8 because it contained invalid byte sequences';

    /** Tomcat 的 wsFrame.textMessageTooBig */
    public const string REASON_TEXT_TOO_BIG = 'The decoded text message was too big for the output buffer and the endpoint does not support partial messages';

    /**
     * @param int|null $maxTextChars 文本消息解码后的字符上限（UTF-16 码元数，Tomcat textBufferSize 默认 8192），null 不限
     */
    public function __construct(private readonly int $maxMessageBytes, private readonly ?int $maxTextChars = null) {}

    /**
     * 追加数据并返回已完整的消息：文本、二进制是拼好的整条，控制帧（close、ping、pong）原样返回。
     *
     * @return list<array{opcode: int, payload: string}>
     */
    public function feed(string $data): array
    {
        $this->buffer .= $data;
        $messages = [];
        while (($frame = $this->nextFrame()) !== null) {
            [$fin, $opcode, $payload] = $frame;
            if ($opcode >= WebSocketFrames::OP_CLOSE) {
                $messages[] = ['opcode' => $opcode, 'payload' => $payload];
                if ($opcode === WebSocketFrames::OP_CLOSE) {
                    $this->buffer = '';
                    break;
                }
                continue;
            }
            if ($opcode === WebSocketFrames::OP_CONTINUATION) {
                if ($this->fragmentOpcode === null) {
                    throw new WebSocketProtocolException(1002, 'Unexpected continuation frame');
                }
                $opcode = $this->fragmentOpcode;
            } elseif ($this->fragmentOpcode !== null) {
                throw new WebSocketProtocolException(1002, 'Expected continuation frame');
            }
            if (strlen($this->fragments) + strlen($payload) > $this->maxMessageBytes) {
                throw new WebSocketProtocolException(1009, 'Message too big');
            }
            $this->fragments .= $payload;
            if (!$fin) {
                $this->fragmentOpcode = $opcode;
                continue;
            }
            $message = $this->fragments;
            $this->fragments = '';
            $this->fragmentOpcode = null;
            if ($opcode === WebSocketFrames::OP_TEXT) {
                if (!mb_check_encoding($message, 'UTF-8')) {
                    throw new WebSocketProtocolException(1007, self::REASON_INVALID_UTF8);
                }
                // 不支持部分消息的端点：解码缓冲区装不下整条文本即关闭；增补平面字符占两个 UTF-16 码元
                if ($this->maxTextChars !== null && strlen(mb_convert_encoding($message, 'UTF-16LE', 'UTF-8')) > 2 * $this->maxTextChars) {
                    throw new WebSocketProtocolException(1009, self::REASON_TEXT_TOO_BIG);
                }
            }
            $messages[] = ['opcode' => $opcode, 'payload' => $message];
        }

        return $messages;
    }

    /**
     * @return array{bool, int, string}|null 数据不足时 null
     */
    private function nextFrame(): ?array
    {
        $available = strlen($this->buffer);
        if ($available < 2) {
            return null;
        }
        $first = ord($this->buffer[0]);
        $second = ord($this->buffer[1]);
        if (($first & 0x70) !== 0) {
            throw new WebSocketProtocolException(1002, 'Reserved bits must be 0');
        }
        $opcode = $first & 0x0F;
        if (!in_array($opcode, [0x0, 0x1, 0x2, 0x8, 0x9, 0xA], true)) {
            throw new WebSocketProtocolException(1002, 'Unknown opcode');
        }
        $fin = ($first & 0x80) !== 0;
        $control = $opcode >= WebSocketFrames::OP_CLOSE;
        if ($control && !$fin) {
            throw new WebSocketProtocolException(1002, 'Fragmented control frame');
        }
        if (($second & 0x80) === 0) {
            throw new WebSocketProtocolException(1002, 'Client frame must be masked');
        }
        $length = $second & 0x7F;
        $offset = 2;
        if ($length === 126) {
            if ($available < 4) {
                return null;
            }
            $length = self::unpackInt('n', substr($this->buffer, 2, 2));
            $offset = 4;
        } elseif ($length === 127) {
            if ($available < 10) {
                return null;
            }
            $length = self::unpackInt('J', substr($this->buffer, 2, 8));
            $offset = 10;
        }
        if ($control && $length > 125) {
            throw new WebSocketProtocolException(1002, 'Control frame too big');
        }
        if ($length < 0 || $length > $this->maxMessageBytes) {
            throw new WebSocketProtocolException(1009, 'Message too big');
        }
        if ($available < $offset + 4 + $length) {
            return null;
        }
        $mask = substr($this->buffer, $offset, 4);
        $payload = substr($this->buffer, $offset + 4, $length);
        $this->buffer = substr($this->buffer, $offset + 4 + $length);
        if ($length > 0) {
            $payload ^= substr(str_repeat($mask, intdiv($length + 3, 4)), 0, $length);
        }

        return [$fin, $opcode, $payload];
    }

    private static function unpackInt(string $format, string $bytes): int
    {
        $values = unpack($format, $bytes);
        if ($values === false || !is_int($values[1] ?? null)) {
            throw new WebSocketProtocolException(1002, 'Invalid frame length');
        }

        return $values[1];
    }
}
