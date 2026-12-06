<?php

declare(strict_types=1);

namespace app\system\oauth2;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * 两张令牌表都带 tenant_id。按令牌值全局识别时由调用方传 globalLookup()，依据是 Java
 * OAuth2AccessTokenMapper#selectByAccessToken、OAuth2RefreshTokenMapper#selectByRefreshToken 标注 @TenantIgnore。
 */
final class OAuth2TokenRepository
{
    public const string ACCESS = 'system_oauth2_access_token';
    public const string REFRESH = 'system_oauth2_refresh_token';

    public function __construct(private readonly YudaoConfig $config) {}

    public static function globalLookup(): TenantScope
    {
        return TenantScope::ignore('按令牌值全局识别：Java selectByAccessToken/selectByRefreshToken 标注 @TenantIgnore');
    }

    private function refreshQuery(ConnectionInterface $conn, TenantScope $scope): BaseQuery
    {
        return Db::notDeleted($scope->table($conn, self::REFRESH), self::REFRESH);
    }

    private function accessQuery(ConnectionInterface $conn, TenantScope $scope): BaseQuery
    {
        return Db::notDeleted($scope->table($conn, self::ACCESS), self::ACCESS);
    }

    /**
     * 按刷新令牌值查找；lock 时加排他锁（当前读）。
     */
    public function selectRefreshToken(ConnectionInterface $conn, TenantScope $scope, string $token, bool $lock): ?OAuth2RefreshTokenDO
    {
        $query = $this->refreshQuery($conn, $scope)->where('refresh_token', '=', $token)->order('id')->limit(1);
        if ($lock) {
            $query->lock(true);
        }
        $row = $query->find();

        return $row === null ? null : OAuth2RefreshTokenDO::fromRow($row, $this->config->zone());
    }

    public function selectAccessToken(ConnectionInterface $conn, TenantScope $scope, string $token): ?OAuth2AccessTokenDO
    {
        $row = $this->accessQuery($conn, $scope)->where('access_token', '=', $token)->order('id')->limit(1)->find();

        return $row === null ? null : OAuth2AccessTokenDO::fromRow($row, $this->config->zone());
    }

    /**
     * 加锁读取同一刷新令牌下的访问令牌（当前读，能看到刚提交的令牌）。
     *
     * @return list<OAuth2AccessTokenDO>
     */
    public function selectAccessTokensByRefreshTokenForUpdate(ConnectionInterface $conn, TenantScope $scope, string $refreshToken): array
    {
        $zone = $this->config->zone();
        $rows = $this->accessQuery($conn, $scope)->where('refresh_token', '=', $refreshToken)->order('id')->lock(true)->select()->toArray();

        return array_values(array_map(static fn(array $row): OAuth2AccessTokenDO => OAuth2AccessTokenDO::fromRow($row, $zone), $rows));
    }

    public function existsAccessToken(ConnectionInterface $conn, TenantScope $scope, int $id): bool
    {
        return $this->accessQuery($conn, $scope)->where('id', '=', $id)->limit(1)->column('id') !== [];
    }

    /**
     * 插入刷新令牌；operator 为本次请求的登录用户（写 creator、updater），匿名请求为 null。
     *
     * @param array<string, mixed> $row
     */
    public function insertRefreshToken(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insert($conn, self::REFRESH, $row, $operator);
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insertAccessToken(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insert($conn, self::ACCESS, $row, $operator);
    }

    /**
     * 逻辑删除一条访问令牌，返回是否由本次删除。
     */
    public function deleteAccessTokenById(ConnectionInterface $conn, TenantScope $scope, int $id): bool
    {
        return Db::markDeleted($scope->table($conn, self::ACCESS)->where('id', '=', $id), self::ACCESS) > 0;
    }

    /**
     * 逻辑删除刷新令牌，返回是否由本次删除。
     */
    public function deleteRefreshToken(ConnectionInterface $conn, TenantScope $scope, string $token): bool
    {
        return Db::markDeleted($scope->table($conn, self::REFRESH)->where('refresh_token', '=', $token), self::REFRESH) > 0;
    }
}
