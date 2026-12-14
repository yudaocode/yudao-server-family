<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * JustAuth AuthUser 中保存到社交用户的项。含令牌，不要写进日志。
 *
 * uuid 是平台用户标识（openid），平台没给时为空串，service 按 Java 报「未获取到用户标识」；nickname、avatar 为 null 表示
 * 平台没给（保存时不更新），小程序为空串；rawUserInfo 是平台返回的用户数据（SocialJson 的值），小程序为 null。
 */
final readonly class AuthUser
{
    public function __construct(
        public string $uuid,
        public ?string $nickname,
        public ?string $avatar,
        public AuthToken $token,
        public mixed $rawUserInfo,
    ) {}
}
