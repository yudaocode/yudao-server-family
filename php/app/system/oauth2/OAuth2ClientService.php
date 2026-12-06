<?php

declare(strict_types=1);

namespace app\system\oauth2;

use app\framework\db\Db;
use app\framework\exception\ServiceException;
use app\system\Enums;
use app\system\ErrorCode;
use think\db\ConnectionInterface;

/**
 * OAuth2 客户端（Java OAuth2ClientServiceImpl#validOAuthClientFromCache，本阶段只用到校验）。
 * system_oauth2_client 没有 tenant_id 列。与 Java 的差异：Java 按 oauth_client 缓存客户端，这里每次查库。
 */
final class OAuth2ClientService
{
    private const string TABLE = 'system_oauth2_client';

    public function __construct(private readonly ConnectionInterface $conn) {}

    /**
     * 客户端存在且启用（不校验密钥、授权类型、scope 与回调地址，登录与刷新都不传）。
     *
     * @return array{clientId: string, accessTokenValiditySeconds: int, refreshTokenValiditySeconds: int}
     */
    public function validOAuthClient(string $clientId): array
    {
        $row = Db::notDeleted(Db::table($this->conn, self::TABLE), self::TABLE)
            ->where('client_id', '=', $clientId)->order('id')->limit(1)->find();
        if ($row === null) {
            throw ServiceException::of(ErrorCode::oauth2ClientNotExists());
        }
        if ((int) $row['status'] === Enums::STATUS_DISABLE) {
            throw ServiceException::of(ErrorCode::oauth2ClientDisable());
        }

        return [
            'clientId' => (string) $row['client_id'],
            'accessTokenValiditySeconds' => (int) $row['access_token_validity_seconds'],
            'refreshTokenValiditySeconds' => (int) $row['refresh_token_validity_seconds'],
        ];
    }
}
