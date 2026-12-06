<?php

declare(strict_types=1);

namespace app\framework\websocket;

/**
 * 客户端违反 RFC 6455：网关以 closeCode 关闭连接，原因取异常消息。
 */
final class WebSocketProtocolException extends \RuntimeException
{
    public function __construct(public readonly int $closeCode, string $reason)
    {
        parent::__construct($reason);
    }
}
