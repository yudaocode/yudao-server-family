<?php

declare(strict_types=1);

namespace app\system\oauth2;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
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
    public const string CODE = 'system_oauth2_code';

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

    /**
     * OAuth2AccessTokenMapper#selectPage：请求租户内 user_id、user_type 精确，client_id 模糊，只取未过期的（expires_time
     * 晚于当前时间），按 id 倒序。
     *
     * @return array{0: int, 1: list<array<string, mixed>>}
     */
    public function selectAccessTokenPage(ConnectionInterface $conn, TenantScope $scope, PageParam $page, ?int $userId, ?int $userType, ?string $clientId): array
    {
        $now = Db::formatTime($this->config->now());
        [$total, $rows] = $page->paginate(function () use ($conn, $scope, $userId, $userType, $clientId, $now): BaseQuery {
            $query = Db::eqIfPresent($this->accessQuery($conn, $scope), 'user_id', $userId);
            $query = Db::eqIfPresent($query, 'user_type', $userType);

            return Db::likeIfPresent($query, 'client_id', $clientId)->where('expires_time', '>', $now);
        }, ['id' => 'desc']);

        return [$total, array_values($rows)];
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
     * 逻辑删除一条访问令牌（Java deleteById：填充 update_time 与 updater），返回是否由本次删除。
     */
    public function deleteAccessTokenById(ConnectionInterface $conn, TenantScope $scope, int $id, ?int $operator): bool
    {
        return Db::markDeletedBy($scope->table($conn, self::ACCESS)->where('id', '=', $id), self::ACCESS, $operator, $this->config->now()) > 0;
    }

    /**
     * 按令牌值逻辑删除刷新令牌（Java 登出的 deleteByRefreshToken 是 delete(Wrapper)：不填充，update_time 只由列的
     * ON UPDATE 改写），返回是否由本次删除。
     */
    public function deleteRefreshToken(ConnectionInterface $conn, TenantScope $scope, string $token): bool
    {
        return Db::markDeleted($scope->table($conn, self::REFRESH)->where('refresh_token', '=', $token), self::REFRESH) > 0;
    }

    /**
     * 按主键逻辑删除一条刷新令牌（Java 刷新过期时的 deleteById：填充 update_time 与 updater），返回是否由本次删除。
     */
    public function deleteRefreshTokenById(ConnectionInterface $conn, TenantScope $scope, int $id, ?int $operator): bool
    {
        return Db::markDeletedBy($scope->table($conn, self::REFRESH)->where('id', '=', $id), self::REFRESH, $operator, $this->config->now()) > 0;
    }

    /**
     * OAuth2CodeMapper：删除这些用户的授权码（Java 按主键 deleteByIds：填充 update_time 与 updater）。
     *
     * @param list<int> $userIds
     */
    public function deleteCodesByUserIds(ConnectionInterface $conn, TenantScope $scope, array $userIds, int $userType, ?int $operator): void
    {
        Db::markDeletedBy(
            Db::notDeleted($scope->table($conn, self::CODE), self::CODE)->whereIn('user_id', $userIds)->where('user_type', '=', $userType),
            self::CODE,
            $operator,
            $this->config->now(),
        );
    }

    /**
     * 这些用户的刷新令牌：先按用户条件读出主键，再按主键升序加排他锁读取（避免无索引条件扩大锁范围；加锁读取排除并发
     * 登出已删除的行）。
     *
     * @param list<int> $userIds
     * @return list<array{id: int, refreshToken: string}>
     */
    public function lockRefreshTokensByUserIds(ConnectionInterface $conn, TenantScope $scope, array $userIds, int $userType): array
    {
        $ids = array_map('intval', $this->refreshQuery($conn, $scope)->whereIn('user_id', $userIds)
            ->where('user_type', '=', $userType)->order('id')->column('id'));
        if ($ids === []) {
            return [];
        }
        $rows = $this->refreshQuery($conn, $scope)->whereIn('id', $ids)->order('id')->lock(true)->field('id, refresh_token')->select()->toArray();

        return array_values(array_map(static fn(array $row): array => ['id' => (int) $row['id'], 'refreshToken' => (string) $row['refresh_token']], $rows));
    }

    /**
     * @param list<int> $userIds
     * @return list<array{id: int, accessToken: string, refreshToken: string}>
     */
    public function selectAccessTokensByUserIds(ConnectionInterface $conn, TenantScope $scope, array $userIds, int $userType): array
    {
        $rows = $this->accessQuery($conn, $scope)->whereIn('user_id', $userIds)->where('user_type', '=', $userType)
            ->order('id')->field('id, access_token, refresh_token')->select()->toArray();

        return array_values(array_map(static fn(array $row): array => [
            'id' => (int) $row['id'],
            'accessToken' => (string) $row['access_token'],
            'refreshToken' => (string) $row['refresh_token'],
        ], $rows));
    }

    /**
     * Java deleteByIds：填充 update_time 与 updater。
     *
     * @param list<int> $ids
     */
    public function deleteRefreshTokensByIds(ConnectionInterface $conn, TenantScope $scope, array $ids, ?int $operator): void
    {
        if ($ids !== []) {
            Db::markDeletedBy($scope->table($conn, self::REFRESH)->whereIn('id', $ids), self::REFRESH, $operator, $this->config->now());
        }
    }

    /**
     * OAuth2RefreshTokenMapper#deleteByExpiresTimeLt 的循环（OAuth2TokenServiceImpl#cleanRefreshToken）：物理删除
     * expires_time 早于「当前时间 - exceedDay 天」的行，不分租户、不看 deleted，每批 deleteLimit 条直到不满一批。
     */
    public function cleanRefreshTokens(ConnectionInterface $conn, int $exceedDay, int $deleteLimit): int
    {
        return Db::cleanBefore($conn, self::REFRESH, 'expires_time', $this->config->now(), $exceedDay, $deleteLimit);
    }

    /**
     * OAuth2AccessTokenMapper#deleteByExpiresTimeLt 的循环（OAuth2TokenServiceImpl#cleanAccessToken），同上。
     */
    public function cleanAccessTokens(ConnectionInterface $conn, int $exceedDay, int $deleteLimit): int
    {
        return Db::cleanBefore($conn, self::ACCESS, 'expires_time', $this->config->now(), $exceedDay, $deleteLimit);
    }
}
