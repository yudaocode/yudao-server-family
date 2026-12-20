<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use app\system\social\provider\AuthUser;
use app\system\social\provider\SocialAuthException;
use app\system\social\provider\SocialCredentials;
use app\system\social\provider\SocialPlatformClient;
use app\system\social\provider\SocialRequest;
use app\system\social\provider\SocialSource;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 社交客户端（Java SocialClientServiceImpl 的客户端管理与授权部分，同 Go social.Service）。
 *
 * 凭据只取本租户启用的社交客户端，不合并 yaml 的全局配置；每次查库，不实现 Java 的客户端缓存（php/AGENTS.md 第 13 节）。
 */
final class SocialClientService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly SocialClientRepository $repository,
        private readonly SocialPlatformClient $platform,
        private readonly LoggerInterface $logger,
    ) {}

    public static function authFailure(string $reason): ServiceException
    {
        return ServiceException::of(ErrorCode::socialUserAuthFailure(), $reason);
    }

    // ========== 管理 ==========

    /**
     * SocialClientServiceImpl#createSocialClient：校验同一用户类型、平台只有一个，再按请求照写（含 id）。
     */
    public function createSocialClient(TenantScope $tenant, ?int $operator, SocialClientSaveReqVO $req): int
    {
        $this->validateUnique($tenant, null, $req->userType, $req->socialType);

        return $this->repository->insert($this->conn, $tenant, [
            'id' => $req->id, 'name' => $req->name, 'social_type' => $req->socialType, 'user_type' => $req->userType,
            'client_id' => $req->clientId, 'client_secret' => $req->clientSecret, 'agent_id' => $req->agentId,
            'public_key' => $req->publicKey, 'status' => $req->status,
        ], $operator);
    }

    /**
     * SocialClientServiceImpl#updateSocialClient：先校验存在（id 为 null 时查不到）与唯一，再只写非 null 的字段。
     */
    public function updateSocialClient(TenantScope $tenant, ?int $operator, SocialClientSaveReqVO $req): void
    {
        if ($req->id === null) {
            throw ServiceException::of(ErrorCode::socialClientNotExists());
        }
        $this->validateExists($tenant, $req->id);
        $this->validateUnique($tenant, $req->id, $req->userType, $req->socialType);
        $values = [
            'name' => $req->name, 'social_type' => $req->socialType, 'user_type' => $req->userType, 'client_id' => $req->clientId,
            'client_secret' => $req->clientSecret, 'status' => $req->status,
        ];
        foreach (['agent_id' => $req->agentId, 'public_key' => $req->publicKey] as $column => $value) {
            if ($value !== null) {
                $values[$column] = $value;
            }
        }
        $this->repository->updateById($this->conn, $tenant, $req->id, $values, $operator);
    }

    public function deleteSocialClient(TenantScope $tenant, ?int $operator, int $id): void
    {
        $this->validateExists($tenant, $id);
        $this->repository->deleteByIds($this->conn, $tenant, [$id], $operator);
    }

    /**
     * SocialClientServiceImpl#deleteSocialClientList：deleteByIds，不校验存在。
     *
     * @param list<int> $ids
     */
    public function deleteSocialClientList(TenantScope $tenant, ?int $operator, array $ids): void
    {
        $this->repository->deleteByIds($this->conn, $tenant, $ids, $operator);
    }

    public function getSocialClient(TenantScope $tenant, int $id): ?SocialClientDO
    {
        return $this->repository->selectById($this->conn, $tenant, $id);
    }

    /**
     * @return array{0: int, 1: list<SocialClientDO>}
     */
    public function getSocialClientPage(TenantScope $tenant, PageParam $page, ?string $name, ?int $socialType, ?int $userType, ?string $clientId, ?int $status): array
    {
        return $this->repository->selectPage($this->conn, $tenant, $page, $name, $socialType, $userType, $clientId, $status);
    }

    private function validateExists(TenantScope $tenant, int $id): void
    {
        if ($this->getSocialClient($tenant, $id) === null) {
            throw ServiceException::of(ErrorCode::socialClientNotExists());
        }
    }

    /**
     * SocialClientServiceImpl#validateSocialClientUnique：同租户、同用户类型、同平台已有另一条即报错。库里已有多条时取第一行
     * （Java selectOne 报系统异常，同 Go）。
     */
    private function validateUnique(TenantScope $tenant, ?int $id, int $userType, int $socialType): void
    {
        $found = $this->repository->selectByType($this->conn, $tenant, $socialType, $userType, 1)[0] ?? null;
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::socialClientUnique());
        }
    }

    // ========== 授权 ==========

    /**
     * Java buildAuthRequest：平台 → 本租户该用户类型的社交客户端（selectOne，须启用）→ 构造请求。凭据不完整、回调地址
     * 不合法等按授权失败返回。
     *
     * @return array{0: SocialRequest, 1: SocialClientDO}
     */
    public function buildAuthRequest(TenantScope $tenant, int $socialType, int $userType, ?string $redirectUri): array
    {
        if (SocialSource::tryFrom($socialType) === null) {
            throw self::authFailure('社交平台未开启');
        }
        $rows = $this->repository->selectByType($this->conn, $tenant, $socialType, $userType, 2);
        if (count($rows) > 1) {
            throw new \RuntimeException('社交客户端有多行');
        }
        $found = $rows[0] ?? null;
        if ($found === null || $found->status !== CommonStatus::ENABLE) {
            throw self::authFailure('社交平台未配置');
        }
        try {
            return [$this->platform->newRequest($socialType, $found->credentials(), $redirectUri), $found];
        } catch (SocialAuthException $e) {
            throw self::authFailure($e->getMessage());
        }
    }

    /**
     * 授权 state 绑定的上下文：租户、用户类型、平台与社交客户端。
     */
    public static function stateBinding(TenantScope $tenant, int $userType, int $socialType, int $clientId): string
    {
        return ($tenant->id() ?? 0) . ':' . $userType . ':' . $socialType . ':' . $clientId;
    }

    /**
     * Java getAuthorizeUrl：state 为去掉连字符的 UUID，写入 Redis 24 小时。小程序没有授权地址，按系统异常。
     */
    public function getAuthorizeUrl(TenantScope $tenant, int $socialType, int $userType, string $redirectUri): string
    {
        [$request, $client] = $this->buildAuthRequest($tenant, $socialType, $userType, $redirectUri);
        $bytes = random_bytes(16);
        $bytes[6] = chr(ord($bytes[6]) & 0x0F | 0x40);
        $bytes[8] = chr(ord($bytes[8]) & 0x3F | 0x80);
        try {
            return $request->authorizeUrl(bin2hex($bytes), self::stateBinding($tenant, $userType, $socialType, $client->id));
        } catch (SocialAuthException $e) {
            throw self::authFailure($e->getMessage());
        }
    }

    /**
     * Java getAuthUser：失败报授权失败（JustAuth 文案）；没有用户标识报「未获取到用户标识」。运行日志不记 state 与授权码。
     */
    public function getAuthUser(TenantScope $tenant, int $userType, int $socialType, SocialRequest $request, SocialClientDO $client, string $code, string $state): AuthUser
    {
        try {
            $user = $request->login($code, $state, self::stateBinding($tenant, $userType, $socialType, $client->id));
        } catch (SocialAuthException $e) {
            $this->logger->info('[getAuthUser][请求社交平台]', ['socialType' => $socialType, 'code' => $e->status, 'msg' => $e->getMessage()]);

            throw self::authFailure($e->userIdentityMissing ? '未获取到用户标识' : $e->getMessage());
        }
        $this->logger->info('[getAuthUser][请求社交平台]', ['socialType' => $socialType, 'code' => 2000]);
        if (SocialCredentials::isBlank($user->uuid)) {
            throw self::authFailure('未获取到用户标识');
        }

        return $user;
    }
}
