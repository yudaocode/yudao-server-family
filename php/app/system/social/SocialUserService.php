<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\db\Transactions;
use app\framework\redis\RedisConnection;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use app\system\social\provider\AuthUser;
use app\system\social\provider\SocialSanitize;
use app\system\user\AdminUserRepository;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 社交用户（Java SocialUserServiceImpl 与 SocialClientServiceImpl#getAuthUser 的保存部分，同 Go social.Service）。与 Java
 * 的差异见 php/AGENTS.md 第 13 节「社交登录」：
 *
 * - 每次登录、绑定都校验并一次性消费 state、向平台换码，不按 type + code + state 复用历史社交用户；未绑定的社交登录留一条
 *   10 分钟的接续记录，供随后带同一 code、state 的账号密码登录绑定；
 * - 不保存、不返回可复用的授权材料（令牌、授权码、state）；
 * - 绑定先在事务外向平台换码，再在一个事务里锁定被绑定的用户、保存社交用户、替换绑定；
 * - 保存社交用户时持有同一身份（平台 + openid）的命名锁，并发的首次保存只得到一行（Java 先查后插，可能重复）。
 */
final class SocialUserService
{
    /** 社交用户各列的最大字符数（system_social_user）。 */
    private const int NICKNAME_MAX_CHARS = 32;
    private const int AVATAR_MAX_CHARS = 255;

    /** 未绑定的社交登录留给「账号密码登录并绑定」的接续记录。 */
    private const int CONTINUATION_TTL_SECONDS = 600;
    private const string CONTINUATION_KEY_PREFIX = 'social_auth_continuation:';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly SocialUserRepository $repository,
        private readonly SocialClientService $clients,
        private readonly AdminUserRepository $users,
        private readonly RedisConnection $redis,
        private readonly LoggerInterface $logger,
    ) {}

    public function getSocialUser(TenantScope $tenant, int $id): ?SocialUserDO
    {
        return $this->repository->selectById($this->conn, $tenant, $id);
    }

    /**
     * Java getSocialUserByCode（社交登录）：校验并消费 state、向平台换取用户并保存，再查绑定的用户编号（没有绑定时为 null）。
     * 不在事务里，与 Java 一致。未绑定时写一条 10 分钟的接续记录，供随后带同一 code、state 的账号密码登录在密码通过后取用。
     */
    public function getSocialUserByCode(TenantScope $tenant, int $userType, int $socialType, string $code, string $state): ?int
    {
        [$request, $client] = $this->clients->buildAuthRequest($tenant, $socialType, $userType, null);
        $user = $this->clients->getAuthUser($tenant, $userType, $socialType, $request, $client, $code, $state);
        $saved = $this->saveAuthUser($tenant, $socialType, $user);
        $bound = $this->repository->selectBindUserIds($this->conn, $tenant, $userType, $saved->id);
        if (count($bound) > 1) {
            throw new \RuntimeException('社交绑定有多行');
        }
        if ($bound !== []) {
            return $bound[0];
        }
        $key = self::continuationKey($tenant->insertId(), $userType, $socialType, $code, $state);
        $value = json_encode(['socialUserId' => $saved->id, 'clientFingerprint' => $client->fingerprint()], JSON_THROW_ON_ERROR);
        $this->redis->run(static function (\Redis $redis) use ($key, $value): void {
            if ($redis->setex($key, self::CONTINUATION_TTL_SECONDS, $value) !== true) {
                throw new \RuntimeException('写入社交登录接续记录失败');
            }
        });

        return null;
    }

    /**
     * Java bindSocialUser：取得社交用户后，在一个事务里锁定被绑定的用户（本租户、未删除、未停用）、保存社交用户、删除该社交
     * 用户已有的绑定与该用户在同一平台的绑定，再插入新绑定。平台请求在事务外。返回 openid。
     *
     * forLogin 为 true（账号密码登录时绑定）时先取同一 code、state 的接续记录（原子 GETDEL），凭据指纹不一致时报授权失败；
     * 个人中心绑定只向平台换码。
     */
    public function bindSocialUser(TenantScope $tenant, int $userId, int $userType, int $socialType, string $code, string $state, ?int $operator, bool $forLogin): string
    {
        [$request, $client] = $this->clients->buildAuthRequest($tenant, $socialType, $userType, null);
        $continuedId = null;
        if ($forLogin) {
            $key = self::continuationKey($tenant->insertId(), $userType, $socialType, $code, $state);
            $value = $this->redis->run(static fn(\Redis $redis): mixed => $redis->rawCommand('GETDEL', $key));
            if (is_string($value)) {
                $record = json_decode($value, true, 4, JSON_THROW_ON_ERROR);
                if (!is_array($record) || !is_int($record['socialUserId'] ?? null) || !is_string($record['clientFingerprint'] ?? null)) {
                    throw new \RuntimeException('社交登录接续记录格式不对');
                }
                if (!hash_equals($client->fingerprint(), $record['clientFingerprint'])) {
                    throw SocialClientService::authFailure('社交平台配置已变更，请重新授权');
                }
                $continuedId = $record['socialUserId'];
            }
        }
        $fetched = $continuedId === null
            ? $this->clients->getAuthUser($tenant, $userType, $socialType, $request, $client, $code, $state)
            : null;
        // 要保存社交用户时，身份锁持有到事务提交或回滚之后；READ COMMITTED 让事务里的查找看到锁的上一个持有者已提交的行
        $bind = fn(): string => Transactions::run($this->conn, function (ConnectionInterface $conn) use ($tenant, $userId, $userType, $socialType, $operator, $continuedId, $fetched): string {
            $user = $this->users->lockForUpdate($conn, $tenant, $userId) ?? throw ServiceException::of(ErrorCode::userNotExists());
            if ($user->status === CommonStatus::DISABLE) {
                throw ServiceException::of(ErrorCode::userIsDisable(), $user->nickname);
            }
            if ($continuedId !== null) {
                $socialUser = $this->repository->selectById($conn, $tenant, $continuedId, true)
                    ?? throw SocialClientService::authFailure('社交用户不存在，请重新授权');
            } else {
                assert($fetched !== null);
                $socialUser = $this->saveSocialUser($conn, $tenant, $socialType, $fetched, $operator);
            }
            $this->repository->deleteBindsBySocialUser($conn, $tenant, $userType, $socialUser->id);
            $this->repository->deleteBindsByUser($conn, $tenant, $userType, $userId, $socialUser->type);
            $this->repository->insertBind($conn, $tenant, $userId, $userType, $socialUser->type, $socialUser->id, $operator);

            return $socialUser->openid;
        }, Transactions::READ_COMMITTED);

        return $fetched === null ? $bind() : $this->withIdentityLock($socialType, $fetched->uuid, $bind);
    }

    /**
     * 社交登录（不在事务里）保存平台返回的社交用户：持有身份锁时查找并更新或插入，插入自动提交后才放锁，同一身份并发的
     * 首次保存只得到一行（见 saveSocialUser）。
     */
    public function saveAuthUser(TenantScope $tenant, int $socialType, AuthUser $user): SocialUserDO
    {
        return $this->withIdentityLock($socialType, $user->uuid, fn(): SocialUserDO => $this->saveSocialUser($this->conn, $tenant, $socialType, $user, null));
    }

    /**
     * 持有同一社交身份（平台 + openid）的命名锁执行（SocialUserRepository#lockIdentity），结束后释放。锁在本服务的连接上，
     * 调用方的写入要在 action 返回前提交。
     *
     * action 正常返回即写入已提交（社交登录的保存是自动提交，绑定由 Transactions::run 提交后才返回），这时释放失败（查询
     * 出错，或 RELEASE_LOCK 报告没有释放）不改变结果：只记警告、照常返回，不把已登记的保存或绑定报成失败；锁随连接关闭
     * 释放（FPM 每个请求新建连接，请求结束时关闭）。action 抛出时释放失败同样不掩盖原异常。
     *
     * @template T
     * @param \Closure(): T $action
     * @return T
     */
    private function withIdentityLock(int $socialType, string $openid, \Closure $action): mixed
    {
        $this->repository->lockIdentity($this->conn, $socialType, $openid);
        try {
            $result = $action();
        } catch (\Throwable $e) {
            try {
                $this->repository->unlockIdentity($this->conn, $socialType, $openid);
            } catch (\Throwable) {
                // 释放失败时锁随连接关闭释放，保留原异常
            }

            throw $e;
        }
        try {
            $this->repository->unlockIdentity($this->conn, $socialType, $openid);
        } catch (\Throwable $e) {
            $this->logger->warning('社交用户已保存，释放身份锁失败，锁随连接关闭释放', ['type' => $socialType, 'exception' => $e::class]);
        }

        return $result;
    }

    /**
     * Java unbindSocialUser：按 type + openid 找社交用户（取编号最小的一条），找不到报 1_002_018_001；删除本人在该平台的全部
     * 绑定（同 Java）。type 或 openid 为 null 时同样找不到。
     */
    public function unbindSocialUser(TenantScope $tenant, int $userId, int $userType, ?int $socialType, ?string $openid): void
    {
        $found = $socialType === null || $openid === null ? null
            : $this->repository->selectByTypeAndOpenid($this->conn, $tenant, $socialType, $openid);
        if ($found === null) {
            throw ServiceException::of(ErrorCode::socialUserNotFound());
        }
        $this->repository->deleteBindsByUser($this->conn, $tenant, $userType, $userId, $found->type);
    }

    /**
     * Java getSocialUserList：用户的绑定 → 社交用户（按编号升序）。
     *
     * @return list<SocialUserDO>
     */
    public function getSocialUserList(TenantScope $tenant, int $userId, int $userType): array
    {
        return $this->repository->selectByIds($this->conn, $tenant, $this->repository->selectBoundSocialUserIds($this->conn, $tenant, $userId, $userType));
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<SocialUserDO>}
     */
    public function getSocialUserPage(TenantScope $tenant, PageParam $page, ?int $type, ?string $nickname, ?string $openid, array $createTime): array
    {
        return $this->repository->selectPage($this->conn, $tenant, $page, $type, $nickname, $openid, $createTime);
    }

    /**
     * Java authSocialUser 的保存部分：按 type + openid（取编号最小的一条）更新，否则插入。不保存可复用的授权材料：token 为
     * NULL、code 为空串、state 为 NULL，原始数据去掉凭据字段；昵称、头像超过列宽时按字符截断，昵称为 null 时插入空串（Java
     * 写库失败）。
     *
     * 调用方持有该身份的命名锁（saveAuthUser、bindSocialUser）：idx_type_openid 是普通索引，Java 同样先查后插，两个请求首次
     * 遇到同一身份时会各插一行，之后按最低编号查找的绑定、解绑就对不上另一行。锁让「查找 → 插入」串行，后到的请求查到前者
     * 已提交的行并更新它。
     */
    private function saveSocialUser(ConnectionInterface $conn, TenantScope $tenant, int $socialType, AuthUser $user, ?int $operator): SocialUserDO
    {
        $rawToken = $user->token->rawTokenJson();
        $rawUser = SocialSanitize::rawUserInfoJson($user->rawUserInfo);
        $nickname = $user->nickname === null ? null : mb_substr($user->nickname, 0, self::NICKNAME_MAX_CHARS, 'UTF-8');
        $avatar = $user->avatar === null ? null : mb_substr($user->avatar, 0, self::AVATAR_MAX_CHARS, 'UTF-8');
        $existing = $this->repository->selectByTypeAndOpenid($conn, $tenant, $socialType, $user->uuid);
        if ($existing !== null) {
            $id = $existing->id;
            $values = [
                'type' => $socialType, 'code' => '', 'state' => null, 'token' => null, 'openid' => $user->uuid,
                'raw_token_info' => $rawToken, 'raw_user_info' => $rawUser,
            ];
            if ($nickname !== null) {
                $values['nickname'] = $nickname;
            }
            if ($avatar !== null) {
                $values['avatar'] = $avatar;
            }
            $this->repository->updateById($conn, $tenant, $id, $values, $operator);
        } else {
            $id = $this->repository->insert($conn, $tenant, [
                'type' => $socialType, 'openid' => $user->uuid, 'raw_token_info' => $rawToken, 'nickname' => $nickname ?? '',
                'avatar' => $avatar, 'raw_user_info' => $rawUser, 'code' => '',
            ], $operator);
        }

        return $this->repository->selectById($conn, $tenant, $id) ?? throw new \RuntimeException('社交用户不能为空');
    }

    /**
     * 接续记录的键：按租户、用户类型、平台与授权码、state 的摘要区分（授权码与 state 不以明文出现在键里）。
     */
    private static function continuationKey(int $tenantId, int $userType, int $socialType, string $code, string $state): string
    {
        return self::CONTINUATION_KEY_PREFIX . $tenantId . ':' . $userType . ':' . $socialType . ':' . hash('sha256', $code . "\n" . $state);
    }
}
