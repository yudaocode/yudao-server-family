<?php

declare(strict_types=1);

namespace app\system\oauth2;

use app\framework\common\enums\CommonStatus;
use app\framework\common\enums\UserType;
use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\db\Transactions;
use app\framework\redis\RedisConnection;
use app\framework\security\LoginUser;
use app\framework\tenant\TenantScope;
use app\framework\web\json\Json;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use app\system\user\AdminUserService;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 访问令牌与刷新令牌（Java OAuth2TokenServiceImpl、OAuth2AccessTokenRedisDAO）。
 *
 * 令牌校验以数据库为准（每次查库）；Redis 的 `oauth2_access_token:{token}` 只按 Java 格式在提交后写入和删除，
 * 供同库运行的 Java 实例读取，失败只记日志。
 *
 * 租户语义（与 Rust、Go 一致，rust/AGENTS.md 第 9 节）：
 * - 按令牌值识别（鉴权、刷新时查找刷新令牌）是全局查询，识别出的令牌归属由安全守卫与请求租户比对（不一致 403）；
 * - 刷新、登出只在令牌所属租户与请求租户一致时进行：刷新报 400「无效的刷新令牌」，登出什么都不做；
 * - 锁序统一为「用户行 → 刷新令牌行 → 访问令牌行」。
 */
final class OAuth2TokenService
{
    private const string REDIS_KEY_PREFIX = 'oauth2_access_token:';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly RedisConnection $redis,
        private readonly OAuth2TokenRepository $repository,
        private readonly OAuth2ClientService $clients,
        private readonly AdminUserService $users,
        private readonly YudaoConfig $config,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * IdUtil.fastSimpleUUID()：随机 UUID v4 去掉横线，32 位小写十六进制（random_bytes 生成）。
     */
    public static function generateToken(): string
    {
        $bytes = random_bytes(16);
        $bytes[6] = chr((ord($bytes[6]) & 0x0F) | 0x40);
        $bytes[8] = chr((ord($bytes[8]) & 0x3F) | 0x80);

        return bin2hex($bytes);
    }

    /**
     * Java createAccessToken：同一事务内锁住用户行并复核启用，先插入刷新令牌再插入访问令牌，提交后写 Redis。
     * operator 为本次请求带的有效令牌对应的用户（写 creator、updater），匿名请求为 null。
     */
    public function createAccessToken(TenantScope $scope, int $userId, int $userType, string $clientId, ?int $operator): OAuth2AccessTokenDO
    {
        $client = $this->clients->validOAuthClient($clientId);
        $tenantId = $scope->insertId();
        $created = Transactions::run($this->conn, function (ConnectionInterface $tx) use ($scope, $userId, $userType, $client, $tenantId, $operator): OAuth2AccessTokenDO {
            if (!$this->lockActiveUser($tx, $scope, $userId, $userType)) {
                throw ServiceException::of(ErrorCode::authLoginUserDisabled());
            }
            $now = $this->config->now();
            $refresh = new OAuth2RefreshTokenDO(
                0,
                $userId,
                $userType,
                self::generateToken(),
                $client['clientId'],
                null,
                $now->modify('+' . $client['refreshTokenValiditySeconds'] . ' seconds'),
                $tenantId,
            );
            $refreshId = $this->repository->insertRefreshToken($tx, [
                'user_id' => $refresh->userId,
                'refresh_token' => $refresh->refreshToken,
                'user_type' => $refresh->userType,
                'client_id' => $refresh->clientId,
                'expires_time' => Db::formatTime($refresh->expiresTime),
                'create_time' => Db::formatTime($now),
                'update_time' => Db::formatTime($now),
                'tenant_id' => $tenantId,
            ], $operator);

            return $this->insertAccessToken($tx, new OAuth2RefreshTokenDO(
                $refreshId,
                $refresh->userId,
                $refresh->userType,
                $refresh->refreshToken,
                $refresh->clientId,
                null,
                $refresh->expiresTime,
                $tenantId,
            ), $client, $operator);
        });
        $this->cacheAccessToken($created);

        return $created;
    }

    /**
     * Java refreshAccessToken：不轮换刷新令牌、不删旧访问令牌；过期时删除该组令牌并返回 401。
     *
     * 只在刷新令牌属于请求租户时处理（Java 跨租户时在构建用户信息处 NPE 返回系统异常；家族统一返回「无效的刷新令牌」）。
     * 刷新令牌已被吊销、用户已停用或删除时同样返回「无效的刷新令牌」。
     */
    public function refreshAccessToken(TenantScope $scope, string $refreshToken, string $clientId, ?int $operator): OAuth2AccessTokenDO
    {
        $found = $this->repository->selectRefreshToken($this->conn, OAuth2TokenRepository::globalLookup(), $refreshToken, false);
        if ($found === null) {
            throw self::invalidRefreshToken();
        }
        $owned = self::owned($scope, $found->tenantId);
        if ($owned === null) {
            $this->logger->warning('刷新令牌不属于请求租户', ['tokenTenant' => $found->tenantId, 'requestTenant' => (string) $scope]);

            throw self::invalidRefreshToken();
        }
        $client = $this->clients->validOAuthClient($clientId);
        if ($clientId !== $found->clientId) {
            throw ServiceException::raw(400, '刷新令牌的客户端编号不正确');
        }
        $result = Transactions::run($this->conn, function (ConnectionInterface $tx) use ($owned, $found, $refreshToken, $client, $operator): array {
            // 锁顺序与吊销一致：先用户行，再刷新令牌；过期与用户状态都按锁住后的当前行判断
            $active = $this->lockActiveUser($tx, $owned, $found->userId, $found->userType);
            $locked = $this->repository->selectRefreshToken($tx, $owned, $refreshToken, true);
            if ($locked === null) {
                throw self::invalidRefreshToken();
            }
            if ($this->config->now() > $locked->expiresTime) {
                // Java 先判过期：删除该组令牌并提交，再返回 401（与用户是否停用无关）
                $removed = $this->removeAccessTokensByRefreshToken($tx, $owned, $refreshToken, null, $operator);
                if ($this->repository->deleteRefreshTokenById($tx, $owned, $locked->id, $operator)) {
                    $removed[] = $refreshToken;
                }

                return ['expired' => true, 'removed' => $removed, 'created' => null];
            }
            if (!$active) {
                throw self::invalidRefreshToken();
            }

            return ['expired' => false, 'removed' => [], 'created' => $this->insertAccessToken($tx, $locked, $client, $operator)];
        });
        if ($result['expired']) {
            $this->uncache($result['removed']);

            throw ServiceException::raw(401, '刷新令牌已过期');
        }
        $created = $result['created'];
        assert($created instanceof OAuth2AccessTokenDO);
        $this->cacheAccessToken($created);

        return $created;
    }

    /**
     * Java checkAccessToken：全局识别；访问令牌查不到时再按刷新令牌查（Java getAccessToken，WebSocket 等只能带一个令牌
     * 的场景）。令牌不存在或过期时抛 401 业务异常。
     */
    public function checkAccessToken(string $token): LoginUser
    {
        $global = OAuth2TokenRepository::globalLookup();
        $found = $this->repository->selectAccessToken($this->conn, $global, $token);
        if ($found === null) {
            $refresh = $this->repository->selectRefreshToken($this->conn, $global, $token, false);
            if ($refresh !== null && $this->config->now() <= $refresh->expiresTime) {
                $found = new OAuth2AccessTokenDO(
                    $refresh->id,
                    $refresh->userId,
                    $refresh->userType,
                    $this->buildUserInfo($this->conn, $refresh->tenantId, $refresh->userId, $refresh->userType),
                    $refresh->refreshToken,
                    $refresh->refreshToken,
                    $refresh->clientId,
                    $refresh->scopes,
                    $refresh->expiresTime,
                    $refresh->tenantId,
                );
            }
        }
        if ($found === null) {
            throw ServiceException::raw(401, '访问令牌不存在');
        }
        if ($this->config->now() > $found->expiresTime) {
            throw ServiceException::raw(401, '访问令牌已过期');
        }

        return self::loginUserOf($found);
    }

    /**
     * Java removeAccessToken：删除同一刷新令牌下的全部访问令牌和刷新令牌。只处理属于请求租户的令牌；令牌不存在、
     * 不属于请求租户或已被并发删除时返回 null，调用方不记登出日志、不清缓存。operator 是请求的登录用户：访问令牌按主键删除、
     * 填充 updater；刷新令牌按令牌值 delete(Wrapper)，不填充。
     */
    public function removeAccessToken(TenantScope $scope, string $accessToken, ?int $operator): ?OAuth2AccessTokenDO
    {
        $found = $this->repository->selectAccessToken($this->conn, OAuth2TokenRepository::globalLookup(), $accessToken);
        if ($found === null) {
            return null;
        }
        $owned = self::owned($scope, $found->tenantId);
        if ($owned === null) {
            $this->logger->warning('退出的令牌不属于请求租户，忽略', ['tokenTenant' => $found->tenantId, 'requestTenant' => (string) $scope]);

            return null;
        }
        $removed = Transactions::run($this->conn, function (ConnectionInterface $tx) use ($owned, $found, $operator): ?array {
            $tokens = $this->removeAccessTokensByRefreshToken($tx, $owned, $found->refreshToken, $found, $operator);
            $refreshDeleted = $this->repository->deleteRefreshToken($tx, $owned, $found->refreshToken);
            if ($tokens === [] && !$refreshDeleted) {
                return null;
            }
            $tokens[] = $found->refreshToken;

            return $tokens;
        });
        if ($removed === null) {
            return null;
        }
        $this->uncache($removed);

        return $found;
    }

    /**
     * OAuth2TokenServiceImpl#getAccessTokenPage，转成 OAuth2AccessTokenRespVO（BeanUtils.toBean）。
     *
     * @return array{0: int, 1: list<array<string, mixed>>}
     */
    public function getAccessTokenPage(TenantScope $scope, PageParam $page, ?int $userId, ?int $userType, ?string $clientId): array
    {
        [$total, $rows] = $this->repository->selectAccessTokenPage($this->conn, $scope, $page, $userId, $userType, $clientId);

        return [$total, array_map($this->toRespVO(...), $rows)];
    }

    /**
     * OAuth2AccessTokenRespVO。
     *
     * @param array<string, mixed> $row
     * @return array{
     *     id: int, accessToken: string, refreshToken: string, userId: int, userType: int, clientId: string,
     *     createTime: ?\DateTimeImmutable, expiresTime: ?\DateTimeImmutable,
     * }
     */
    private function toRespVO(array $row): array
    {
        $zone = $this->config->zone();

        return [
            'id' => (int) $row['id'],
            'accessToken' => (string) $row['access_token'],
            'refreshToken' => (string) $row['refresh_token'],
            'userId' => (int) $row['user_id'],
            'userType' => (int) $row['user_type'],
            'clientId' => (string) $row['client_id'],
            'createTime' => Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
            'expiresTime' => Db::parseTime((string) $row['expires_time'], $zone),
        ];
    }

    /**
     * OAuth2TokenServiceImpl#removeAdminUserTokens：在调用方事务里按租户删除这些管理员的授权码、访问令牌（按主键升序逐个
     * 删）与刷新令牌，每批 500 个用户；返回提交后要清理缓存的令牌值（访问令牌、它的刷新令牌、刷新令牌，去重）。
     *
     * 调用方在 READ COMMITTED 事务里先锁了用户行，并发签发在锁用户行时等待并看到新状态。锁序为用户行 → 刷新令牌行 →
     * 访问令牌行（Java 先删访问令牌再删刷新令牌；与登出锁序一致先锁刷新令牌，删除结果不变，同 Go）。
     *
     * 删除都填充 update_time 与 updater（operator 为操作的管理员）。
     *
     * @param list<int> $userIds
     * @return list<string>
     */
    public function removeAdminUserTokens(ConnectionInterface $tx, TenantScope $scope, array $userIds, ?int $operator): array
    {
        $tokens = [];
        foreach (array_chunk(array_values(array_unique($userIds)), 500) as $batch) {
            $this->repository->deleteCodesByUserIds($tx, $scope, $batch, UserType::ADMIN, $operator);
            $refreshTokens = $this->repository->lockRefreshTokensByUserIds($tx, $scope, $batch, UserType::ADMIN);
            $accessTokens = $this->repository->selectAccessTokensByUserIds($tx, $scope, $batch, UserType::ADMIN);
            foreach ($accessTokens as $item) {
                $this->repository->deleteAccessTokenById($tx, $scope, $item['id'], $operator);
            }
            $this->repository->deleteRefreshTokensByIds($tx, $scope, array_map(static fn(array $item): int => $item['id'], $refreshTokens), $operator);
            array_push(
                $tokens,
                ...array_map(static fn(array $item): string => $item['accessToken'], $accessTokens),
                ...array_map(static fn(array $item): string => $item['refreshToken'], $accessTokens),
                ...array_map(static fn(array $item): string => $item['refreshToken'], $refreshTokens),
            );
        }

        return array_values(array_unique($tokens));
    }

    /**
     * removeAdminUserTokens 提交后清理令牌缓存（Java afterCompletion）：失败时重试一次，仍失败只记日志（账号变更已提交）。
     *
     * @param list<string> $tokens
     */
    public function uncacheAfterCommit(array $tokens): void
    {
        if ($tokens === []) {
            return;
        }
        try {
            $this->deleteCache($tokens);
        } catch (\Throwable $e) {
            $this->logger->warning('清理访问令牌缓存失败，重试一次', ['count' => count($tokens), 'error' => $e->getMessage()]);
            $this->uncache($tokens);
        }
    }

    /**
     * Java cleanRefreshToken：物理删除过期 exceedDay 天的刷新令牌（忽略租户），返回删除条数。
     */
    public function cleanRefreshToken(int $exceedDay, int $deleteLimit): int
    {
        return $this->repository->cleanRefreshTokens($this->conn, $exceedDay, $deleteLimit);
    }

    /**
     * Java cleanAccessToken：物理删除过期 exceedDay 天的访问令牌（忽略租户），返回删除条数。Redis 里的缓存不动
     * （同 Java：缓存的过期时间就是令牌的过期时间，早已过期）。
     */
    public function cleanAccessToken(int $exceedDay, int $deleteLimit): int
    {
        return $this->repository->cleanAccessTokens($this->conn, $exceedDay, $deleteLimit);
    }

    /**
     * @param array{clientId: string, accessTokenValiditySeconds: int, refreshTokenValiditySeconds: int} $client
     */
    private function insertAccessToken(ConnectionInterface $tx, OAuth2RefreshTokenDO $refresh, array $client, ?int $operator): OAuth2AccessTokenDO
    {
        $info = $this->buildUserInfo($tx, $refresh->tenantId, $refresh->userId, $refresh->userType);
        $now = $this->config->now();
        $token = self::generateToken();
        $expires = $now->modify('+' . $client['accessTokenValiditySeconds'] . ' seconds');
        $id = $this->repository->insertAccessToken($tx, [
            'user_id' => $refresh->userId,
            'user_type' => $refresh->userType,
            'user_info' => $info,
            'access_token' => $token,
            'refresh_token' => $refresh->refreshToken,
            'client_id' => $client['clientId'],
            'scopes' => $refresh->scopes,
            'expires_time' => Db::formatTime($expires),
            'create_time' => Db::formatTime($now),
            'update_time' => Db::formatTime($now),
            'tenant_id' => $refresh->tenantId,
        ], $operator);

        return new OAuth2AccessTokenDO(
            $id,
            $refresh->userId,
            $refresh->userType,
            $info,
            $token,
            $refresh->refreshToken,
            $client['clientId'],
            $refresh->scopes,
            $expires,
            $refresh->tenantId,
        );
    }

    /**
     * 签发前在事务里锁住用户行并复核状态（只对管理员）；用户已删除或停用时返回 false。
     */
    private function lockActiveUser(ConnectionInterface $tx, TenantScope $scope, int $userId, int $userType): bool
    {
        if ($userType !== UserType::ADMIN) {
            return true;
        }
        $user = $this->users->lockForToken($tx, $scope, $userId);

        return $user !== null && $user->status === CommonStatus::ENABLE;
    }

    /**
     * Java buildUserInfo：管理员为 {nickname, deptId}（deptId 为字符串或 null），其它用户类型为空对象。
     */
    private function buildUserInfo(ConnectionInterface $conn, int $tenantId, int $userId, int $userType): string
    {
        if ($userId <= 0 || $userType !== UserType::ADMIN) {
            return '{}';
        }
        $user = $this->users->getUser(TenantScope::of($tenantId), $userId, $conn);
        if ($user === null) {
            throw new \RuntimeException('构建令牌用户信息时用户不存在');
        }

        return Json::encode([
            'nickname' => $user->nickname,
            'deptId' => $user->deptId === null ? null : (string) $user->deptId,
        ]);
    }

    /**
     * 删除同一刷新令牌下的访问令牌（租户内），返回实际被本次删除的访问令牌值。
     * 锁序：先锁刷新令牌行，等并发的刷新签发提交并挡住之后的签发；再加锁读取该组访问令牌。
     *
     * @return list<string>
     */
    private function removeAccessTokensByRefreshToken(ConnectionInterface $tx, TenantScope $scope, string $refreshToken, ?OAuth2AccessTokenDO $current, ?int $operator): array
    {
        $this->repository->selectRefreshToken($tx, $scope, $refreshToken, true);
        $tokens = $this->repository->selectAccessTokensByRefreshTokenForUpdate($tx, $scope, $refreshToken);
        if ($current !== null) {
            $present = false;
            foreach ($tokens as $item) {
                $present = $present || $item->id === $current->id;
            }
            if (!$present) {
                $tokens[] = $current;
            }
        }
        $removed = [];
        foreach ($tokens as $item) {
            if ($this->repository->deleteAccessTokenById($tx, $scope, $item->id, $operator)) {
                $removed[] = $item->accessToken;
            }
        }

        return $removed;
    }

    /**
     * 令牌所属租户与请求租户一致时，返回令牌所属租户的作用域。
     */
    private static function owned(TenantScope $request, int $tokenTenantId): ?TenantScope
    {
        return $request->id() === $tokenTenantId ? TenantScope::of($tokenTenantId) : null;
    }

    private static function invalidRefreshToken(): ServiceException
    {
        return ServiceException::raw(400, '无效的刷新令牌');
    }

    private static function loginUserOf(OAuth2AccessTokenDO $token): LoginUser
    {
        $info = [];
        $decoded = json_decode($token->userInfo, true);
        if (is_array($decoded)) {
            foreach ($decoded as $key => $value) {
                if (is_string($value)) {
                    $info[(string) $key] = $value;
                }
            }
        }
        $scopes = [];
        if ($token->scopes !== null) {
            $decodedScopes = json_decode($token->scopes, true);
            if (is_array($decodedScopes)) {
                $scopes = array_values(array_filter($decodedScopes, 'is_string'));
            }
        }

        return new LoginUser($token->userId, $token->userType, $token->tenantId, $scopes, $token->expiresTime, $info);
    }

    /**
     * 提交后写 Redis 缓存（Java JsonUtils.toJsonString(OAuth2AccessTokenDO)，审计字段置空）。失败只记日志；写入后按
     * 令牌所属租户复核令牌行仍在，已被并发撤销或复核失败时删掉刚写的缓存（鉴权仍以数据库为准）。
     */
    private function cacheAccessToken(OAuth2AccessTokenDO $token): void
    {
        $ttl = $token->expiresTime->getTimestamp() - $this->config->now()->getTimestamp();
        if ($ttl <= 0) {
            return;
        }
        try {
            $value = Json::encode([
                'id' => $token->id,
                'accessToken' => $token->accessToken,
                'refreshToken' => $token->refreshToken,
                'userId' => $token->userId,
                'userType' => $token->userType,
                'userInfo' => self::jsonOrNull($token->userInfo),
                'clientId' => $token->clientId,
                'scopes' => self::jsonOrNull($token->scopes),
                'expiresTime' => $token->expiresTime,
                'tenantId' => $token->tenantId,
                'createTime' => null,
                'updateTime' => null,
                'creator' => null,
                'updater' => null,
                'deleted' => null,
            ]);
            $key = self::REDIS_KEY_PREFIX . $token->accessToken;
            $saved = $this->redis->run(static fn(\Redis $redis): mixed => $redis->setex($key, $ttl, $value));
            if ($saved !== true) {
                throw new \RuntimeException('SETEX 没有确认写入');
            }
        } catch (\Throwable $e) {
            $this->logger->warning('写入访问令牌缓存失败，令牌已生效', ['userId' => $token->userId, 'error' => $e->getMessage()]);

            return;
        }
        try {
            $alive = $this->repository->existsAccessToken($this->conn, TenantScope::of($token->tenantId), $token->id);
        } catch (\Throwable $e) {
            $this->logger->warning('复核访问令牌失败，删除刚写入的缓存', ['userId' => $token->userId, 'error' => $e->getMessage()]);
            $alive = false;
        }
        if (!$alive) {
            $this->uncache([$token->accessToken]);
        }
    }

    private static function jsonOrNull(?string $text): mixed
    {
        if ($text === null) {
            return null;
        }
        $decoded = json_decode($text, false);

        return json_last_error() === JSON_ERROR_NONE ? $decoded : null;
    }

    /**
     * 提交后删除 Redis 缓存，失败只记日志。
     *
     * @param list<string> $tokens
     */
    private function uncache(array $tokens): void
    {
        if ($tokens === []) {
            return;
        }
        try {
            $this->deleteCache($tokens);
        } catch (\Throwable $e) {
            $this->logger->error('清理访问令牌缓存失败', ['count' => count($tokens), 'error' => $e->getMessage()]);
        }
    }

    /**
     * @param list<string> $tokens
     */
    private function deleteCache(array $tokens): void
    {
        $keys = array_map(static fn(string $token): string => self::REDIS_KEY_PREFIX . $token, $tokens);
        $this->redis->run(static fn(\Redis $redis): mixed => $redis->del($keys));
    }
}
