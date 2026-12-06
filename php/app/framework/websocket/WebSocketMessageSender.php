<?php

declare(strict_types=1);

namespace app\framework\websocket;

/**
 * 网关进程内的 WebSocket 发送（Java WebSocketMessageSender#sendObject 的本机投递）：信封 {type, content}，
 * content 是 $content 经 Java 线格式序列化的 JSON 文本。
 */
interface WebSocketMessageSender
{
    /**
     * @param int|null $tenantId 消息租户，null 不按租户过滤
     * @param int|null $userId null 时发给该用户类型的全部连接
     */
    public function sendObject(?int $tenantId, int $userType, ?int $userId, string $type, mixed $content): void;
}
