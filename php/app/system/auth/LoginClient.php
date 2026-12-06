<?php

declare(strict_types=1);

namespace app\system\auth;

/**
 * 请求方信息，写登录日志用。operator 为请求携带的有效登录令牌对应的用户（审计字段 creator、updater），匿名请求为 null。
 */
final readonly class LoginClient
{
    public function __construct(
        public string $ip,
        public string $userAgent,
        public ?int $operator,
    ) {}
}
