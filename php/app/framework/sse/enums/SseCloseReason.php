<?php

declare(strict_types=1);

namespace app\framework\sse\enums;

/**
 * SSE 关闭原因（Java SseCloseReasonEnum）：close 事件的 reason、reconnect 与 message。
 */
enum SseCloseReason: string
{
    case REPLACED = 'REPLACED';
    case CLIENT_CLOSE = 'CLIENT_CLOSE';
    case SHUTDOWN = 'SHUTDOWN';
    case TOKEN_INVALID = 'TOKEN_INVALID';

    public function reconnect(): bool
    {
        return $this === self::SHUTDOWN;
    }

    public function message(): string
    {
        return match ($this) {
            self::REPLACED => '同一客户端重新连接，旧连接被替换',
            self::CLIENT_CLOSE => '客户端主动关闭',
            self::SHUTDOWN => '服务端停机，请重连其它节点',
            self::TOKEN_INVALID => '访问令牌已失效，请重新登录',
        };
    }
}
