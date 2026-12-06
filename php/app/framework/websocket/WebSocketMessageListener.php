<?php

declare(strict_types=1);

namespace app\framework\websocket;

use app\framework\security\LoginUser;

/**
 * WebSocket 入站消息的监听（Java WebSocketMessageListener）：按信封的 type 分派，由 infra 等业务模块实现，在网关命令里登记。
 * 监听在发送者的会话租户下执行，抛出的异常由网关记日志，连接保持、不回包。
 */
interface WebSocketMessageListener
{
    /** 监听的消息类型。 */
    public function type(): string;

    /**
     * @param LoginUser $user 发送者（握手时的登录用户，租户取其 tenantId）
     * @param string|null $content 信封的 content（JSON 文本）
     */
    public function onMessage(LoginUser $user, ?string $content, WebSocketMessageSender $sender): void;
}
