<?php

declare(strict_types=1);

namespace app\infra\websocket;

use app\framework\common\enums\UserType;
use app\framework\security\LoginUser;
use app\framework\web\json\JsonBody;
use app\framework\websocket\WebSocketMessageListener;
use app\framework\websocket\WebSocketMessageSender;

/**
 * WebSocket 示例监听（Java DemoWebSocketMessageListener）：收到 demo-message-send {toUserId?, text}，
 * 有 toUserId 时单发给该管理员，否则群发给发送者租户的全部管理员，消息类型 demo-message-receive {fromUserId, text, single}。
 * toUserId 为空串时按 null 处理（Jackson 默认把空串转成 null）。
 */
final class DemoWebSocketMessageListener implements WebSocketMessageListener
{
    private const array TYPES = ['toUserId' => 'long', 'text' => 'string'];

    public function type(): string
    {
        return 'demo-message-send';
    }

    public function onMessage(LoginUser $user, ?string $content, WebSocketMessageSender $sender): void
    {
        if ($content === null) {
            throw new \InvalidArgumentException('消息内容为空');
        }
        $body = json_decode($content, false, 512, JSON_THROW_ON_ERROR);
        if (!$body instanceof \stdClass) {
            throw new \InvalidArgumentException('消息内容不是 JSON 对象');
        }
        $data = JsonBody::bind($body, self::TYPES);
        $toUserId = $data['toUserId'];
        $receive = ['fromUserId' => $user->id, 'text' => $data['text'], 'single' => $toUserId !== null];
        $sender->sendObject($user->tenantId, UserType::ADMIN, $toUserId, 'demo-message-receive', $receive);
    }
}
