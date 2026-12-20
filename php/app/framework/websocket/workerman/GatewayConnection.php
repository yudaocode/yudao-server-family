<?php

declare(strict_types=1);

namespace app\framework\websocket\workerman;

use app\framework\websocket\WebSocketReader;
use Workerman\Connection\TcpConnection;

/**
 * 网关上一条 TCP 连接的状态：先按 HTTP 读请求头，之后升级为 WebSocket、转为 SSE 流，或响应后关闭。
 */
final class GatewayConnection
{
    public const int HTTP = 0;
    public const int WEBSOCKET = 1;
    public const int SSE = 2;
    public const int CLOSED = 3;

    public int $mode = self::HTTP;
    public string $buffer = '';
    public ?WebSocketReader $reader = null;
    public ?PushSession $session = null;

    public function __construct(public readonly TcpConnection $connection) {}
}
