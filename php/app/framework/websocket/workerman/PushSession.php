<?php

declare(strict_types=1);

namespace app\framework\websocket\workerman;

use app\framework\security\LoginUser;

/**
 * 一个已鉴权的长连接会话（WebSocket 或 SSE）：登录用户、建连时的令牌（用于定期复核）与可选的 clientId。
 * 租户只取登录用户的 tenantId（Java WebSocketFrameworkUtils、SseConnection）。
 */
final class PushSession
{
    /** 最近一次确认写出过数据的时间（毫秒），与当时的累计字节数。 */
    public int $activeMillis;
    public int $writtenBytes = 0;

    public function __construct(
        public readonly string $id,
        public readonly GatewayConnection $state,
        public LoginUser $user,
        public readonly string $token,
        public readonly ?string $clientId,
        public readonly int $createdMillis,
    ) {
        $this->activeMillis = $createdMillis;
    }

    /**
     * 同一用户（租户、用户类型、用户编号）且同一非空 clientId。
     */
    public function sameClient(LoginUser $user, ?string $clientId): bool
    {
        return $clientId !== null && $this->clientId === $clientId && $this->sameUser($user);
    }

    public function sameUser(LoginUser $user): bool
    {
        return $this->user->tenantId === $user->tenantId && $this->user->userType === $user->userType && $this->user->id === $user->id;
    }

    /**
     * 是否属于投递目标：tenantId 为 null 不过滤租户，userId 为 null 不过滤用户。
     */
    public function matches(?int $tenantId, int $userType, ?int $userId): bool
    {
        return ($tenantId === null || $this->user->tenantId === $tenantId)
            && $this->user->userType === $userType
            && ($userId === null || $this->user->id === $userId);
    }
}
