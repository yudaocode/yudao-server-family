<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\common\exception\ServiceException;
use app\framework\redis\RedisConnection;
use app\framework\tenant\TenantScope;
use app\system\ErrorCode;

/**
 * 扫码登录的 Redis 存取（Java AdminAuthQrcodeRedisDAO）：一个 Hash 保存状态、用户编号和领取凭证摘要，三段 Lua 与 Java
 * 逐字相同。键 `auth_qrcode:{qrcodeId}`，有租户上下文时追加 `:{tenantId}`（RedisKeyConstants.AUTH_QRCODE）。
 */
final class AuthQrcodeStore
{
    /** AdminAuthQrcodeRedisDAO.EXPIRE_TIME。 */
    public const int EXPIRE_SECONDS = 180;
    /** AuthQrcodeStatusEnum：等待手机确认、手机已确认等待电脑领取。 */
    public const int STATUS_WAITING = 0;
    public const int STATUS_CONFIRMED = 1;

    /** 创建等待确认的二维码并原子设置过期时间；已有编号不覆盖。ARGV：等待状态、凭证摘要、有效秒数。 */
    private const string CREATE_SCRIPT = <<<'LUA'
        if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
        redis.call('HSET', KEYS[1], 'status', ARGV[1], 'secretHash', ARGV[2])
        redis.call('EXPIRE', KEYS[1], ARGV[3])
        return 1
        LUA;

    /** 等待确认时绑定用户；同一用户重复确认直接返回，其他用户不能覆盖；不刷新 TTL。ARGV：用户编号、等待状态、确认状态。 */
    private const string CONFIRM_SCRIPT = <<<'LUA'
        local status = redis.call('HGET', KEYS[1], 'status')
        if not status then return nil end
        if status == ARGV[3] then return redis.call('HGET', KEYS[1], 'userId') end
        if status ~= ARGV[2] then return nil end
        redis.call('HSET', KEYS[1], 'userId', ARGV[1], 'status', ARGV[3])
        return ARGV[1]
        LUA;

    /** 校验领取凭证，返回状态和用户；已确认时原子删除，只能领取一次。ARGV：凭证摘要、等待状态、确认状态。 */
    private const string POLL_SCRIPT = <<<'LUA'
        if redis.call('HGET', KEYS[1], 'secretHash') ~= ARGV[1] then return {} end
        local status = redis.call('HGET', KEYS[1], 'status')
        if status == ARGV[2] then return {status} end
        if status ~= ARGV[3] then return {} end
        local userId = redis.call('HGET', KEYS[1], 'userId')
        if not userId then return {} end
        redis.call('DEL', KEYS[1])
        return {status, userId}
        LUA;

    public function __construct(private readonly RedisConnection $redis) {}

    public static function key(TenantScope $scope, string $qrcodeId): string
    {
        $tenantId = $scope->id();

        return 'auth_qrcode:' . $qrcodeId . ($tenantId === null ? '' : ':' . $tenantId);
    }

    public function create(TenantScope $scope, string $qrcodeId, string $secretHash): void
    {
        $created = $this->eval(self::CREATE_SCRIPT, [
            self::key($scope, $qrcodeId), (string) self::STATUS_WAITING, $secretHash, (string) self::EXPIRE_SECONDS,
        ]);
        if ((int) $created !== 1) {
            throw ServiceException::of(ErrorCode::authQrcodeInvalid());
        }
    }

    /**
     * 过期或已领取报 1_002_000_009，已被别的用户确认报 1_002_000_010，同一用户重复确认照常成功。
     */
    public function confirm(TenantScope $scope, string $qrcodeId, int $userId): void
    {
        $user = (string) $userId;
        $confirmed = $this->eval(self::CONFIRM_SCRIPT, [
            self::key($scope, $qrcodeId), $user, (string) self::STATUS_WAITING, (string) self::STATUS_CONFIRMED,
        ]);
        if ($confirmed === null) {
            throw ServiceException::of(ErrorCode::authQrcodeInvalid());
        }
        if ((string) $confirmed !== $user) {
            throw ServiceException::of(ErrorCode::authQrcodeAlreadyConfirmed());
        }
    }

    /**
     * 返回状态与（已确认时的）用户编号；过期、已领取或凭证不正确报 1_002_000_009。
     *
     * @return array{0: int, 1: ?int}
     */
    public function poll(TenantScope $scope, string $qrcodeId, string $secretHash): array
    {
        $result = $this->eval(self::POLL_SCRIPT, [
            self::key($scope, $qrcodeId), $secretHash, (string) self::STATUS_WAITING, (string) self::STATUS_CONFIRMED,
        ]);
        if (!is_array($result) || $result === []) {
            throw ServiceException::of(ErrorCode::authQrcodeInvalid());
        }
        if ((string) $result[0] === (string) self::STATUS_WAITING) {
            return [self::STATUS_WAITING, null];
        }
        if (!isset($result[1]) || preg_match('/^-?\d{1,19}$/', (string) $result[1]) !== 1) {
            throw new \RuntimeException('扫码登录的领取结果缺少用户编号');
        }

        return [self::STATUS_CONFIRMED, (int) $result[1]];
    }

    /**
     * 执行脚本：phpredis 把 nil 回复读成 false，与脚本出错相同，按 getLastError 区分；nil 返回 null。
     *
     * @param list<string> $args 第一个是 KEYS[1]，其余为 ARGV
     */
    private function eval(string $script, array $args): mixed
    {
        return $this->redis->run(static function (\Redis $redis) use ($script, $args): mixed {
            $redis->clearLastError();
            $result = $redis->eval($script, $args, 1);
            if ($result === false) {
                if ($redis->getLastError() !== null) {
                    throw new \RuntimeException('执行 Redis 脚本失败');
                }

                return null;
            }

            return $result;
        });
    }
}
