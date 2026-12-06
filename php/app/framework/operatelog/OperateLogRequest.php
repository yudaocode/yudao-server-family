<?php

declare(strict_types=1);

namespace app\framework\operatelog;

use app\framework\web\ClientInfo;
use app\framework\web\HttpRequest;
use app\framework\web\WebSecurity;

/**
 * 操作人与请求信息（LogRecordServiceImpl#fillUserFields、fillRequestFields）。匿名请求 userId 为 0。
 */
final readonly class OperateLogRequest
{
    public function __construct(
        public int $userId,
        public int $userType,
        public string $method,
        public string $url,
        public string $userIp,
        public string $userAgent,
    ) {}

    public static function of(HttpRequest $request): self
    {
        $user = WebSecurity::loginUser($request);

        return new self(
            $user->id ?? 0,
            $user->userType ?? 0,
            $request->method(),
            '/' . ltrim($request->pathinfo(), '/'),
            ClientInfo::ip($request),
            ClientInfo::userAgent($request),
        );
    }

    /**
     * 审计字段 creator、updater 的值，匿名时为 null。
     */
    public function operator(): ?int
    {
        return $this->userId === 0 ? null : $this->userId;
    }
}
