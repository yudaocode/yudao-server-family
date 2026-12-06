<?php

declare(strict_types=1);

namespace app\system\oauth2;

use app\framework\db\Db;

/**
 * system_oauth2_access_token 的一行；按刷新令牌临时构造时 id 是刷新令牌行的编号（Java getAccessToken 的兜底）。
 */
final readonly class OAuth2AccessTokenDO
{
    public function __construct(
        public int $id,
        public int $userId,
        public int $userType,
        public string $userInfo,
        public string $accessToken,
        public string $refreshToken,
        public string $clientId,
        public ?string $scopes,
        public \DateTimeImmutable $expiresTime,
        public int $tenantId,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (int) $row['user_id'],
            (int) $row['user_type'],
            (string) ($row['user_info'] ?? ''),
            (string) $row['access_token'],
            (string) $row['refresh_token'],
            (string) $row['client_id'],
            isset($row['scopes']) ? (string) $row['scopes'] : null,
            Db::parseTime((string) $row['expires_time'], $zone) ?? throw new \UnexpectedValueException('缺少过期时间'),
            (int) $row['tenant_id'],
        );
    }
}
