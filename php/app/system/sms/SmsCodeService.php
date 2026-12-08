<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\config\YudaoConfig;
use app\framework\exception\ServiceException;
use app\framework\redis\RedisConnection;
use app\framework\tenant\TenantScope;
use app\system\ErrorCode;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 短信验证码（Java SmsCodeServiceImpl、SmsCodeRedisDAO），yudao.sms-code.* 取 Java 默认值：有效 10 分钟、发送间隔 1 分钟、
 * 每日 10 条、IP 每日 20 条与每小时 10 条、错误 5 次；验证码范围可配置（YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END）。
 *
 * 与 Java 的差异（同 Go）：验证码绑定签发租户（Java SmsCodeDO 为 @TenantIgnore，A 租户收到的验证码可在 B 租户使用）；
 * 同一手机号的签发用 Redis 锁串行（Java 先查最新一条再插入，并发签发时都通过）。
 */
final class SmsCodeService
{
    private const int EXPIRE_SECONDS = 600;
    private const int SEND_FREQUENCY_SECONDS = 60;
    private const int SEND_MAXIMUM_PER_DAY = 10;
    private const int SEND_MAXIMUM_PER_IP_PER_DAY = 20;
    private const int SEND_MAXIMUM_PER_IP_PER_HOUR = 10;
    private const int VALIDATE_MAXIMUM_QUANTITY = 5;

    /** 签发锁的有效期：远小于发送间隔，进程中途退出时最多影响这段时间。 */
    private const int SEND_LOCK_SECONDS = 10;

    /** SmsCodeRedisDAO 的 Lua 脚本（原样）：占用一次额度，超过上限时归还并返回 0。 */
    private const string RESERVE_SCRIPT = "local count = redis.call('INCR', KEYS[1])\n"
        . "if count == 1 then\n"
        . "    redis.call('EXPIRE', KEYS[1], ARGV[2])\n"
        . "end\n"
        . "if count > tonumber(ARGV[1]) then\n"
        . "    redis.call('DECR', KEYS[1])\n"
        . "    return 0\n"
        . "end\n"
        . "return 1\n";

    /** SmsCodeRedisDAO 的 Lua 脚本（原样）：归还一次额度。 */
    private const string RELEASE_SCRIPT = "if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then\n"
        . "    return redis.call('DECR', KEYS[1])\n"
        . "end\n"
        . "return 0\n";

    /** 只删除自己持有的签发锁。 */
    private const string UNLOCK_SCRIPT = "if redis.call('GET', KEYS[1]) == ARGV[1] then\n"
        . "    return redis.call('DEL', KEYS[1])\n"
        . "end\n"
        . "return 0\n";

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly SmsCodeRepository $repository,
        private readonly SmsSendService $sender,
        private readonly RedisConnection $redis,
        private readonly YudaoConfig $config,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * SmsCodeServiceImpl#sendSmsCode：创建验证码记录后按场景的模板发送（参数 code，短信日志里遮蔽）。不在事务里：发送
     * 失败时验证码记录与 IP 额度保留（同 Java）。验证码绑定 scope 的租户。
     */
    public function sendSmsCode(TenantScope $scope, ?int $operator, string $mobile, int $scene, string $ip): void
    {
        $templateCode = SmsConstants::SCENE_TEMPLATE_CODES[$scene] ?? null;
        if ($templateCode === null) {
            throw new \RuntimeException('验证码场景(' . $scene . ') 查找不到配置');
        }
        $tenantId = self::codeTenantId($scope);
        $code = $this->createSmsCode($operator, $tenantId, $mobile, $scene, $ip);
        $params = new \stdClass();
        $params->{SmsConstants::CODE_PARAM} = $code;
        $this->sender->sendSingleSms($operator, $mobile, null, null, $templateCode, $params, SmsConstants::CODE_PARAM);
    }

    /**
     * SmsCodeServiceImpl#useSmsCode：校验后按「未使用」条件认领，并发认领时只有一个成功、其余报已使用。$conn 为调用方
     * 的事务连接（找回密码的 @Transactional），null 时用本请求的连接。
     */
    public function useSmsCode(?ConnectionInterface $conn, TenantScope $scope, ?int $operator, string $mobile, string $code, int $scene, string $usedIp): void
    {
        $conn ??= $this->conn;
        $tenantId = self::codeTenantId($scope);
        $last = $this->validateSmsCode($conn, $tenantId, $mobile, $code, $scene);
        if ($this->repository->claim($conn, $last, $usedIp, $operator) === 0) {
            throw ServiceException::of(ErrorCode::smsCodeUsed());
        }
    }

    /**
     * 验证码绑定的租户：须为真实租户（编号大于 0）。忽略租户的上下文没有可绑定的租户，按系统异常拒绝。
     */
    private static function codeTenantId(TenantScope $scope): int
    {
        $id = $scope->id();
        if ($id === null || $id <= 0) {
            throw new \RuntimeException('短信验证码需要真实租户');
        }

        return $id;
    }

    /**
     * SmsCodeServiceImpl#createSmsCode：发送间隔按手机号 + 场景，当日条数按手机号（都跨租户），再依次占用 IP 当日与当前
     * 小时的额度（小时额度不足时归还当日额度）。同一手机号的签发串行。
     */
    private function createSmsCode(?int $operator, int $tenantId, string $mobile, int $scene, string $ip): string
    {
        $lockKey = 'sms_code_send_lock:' . $mobile;
        $token = bin2hex(random_bytes(16));
        $locked = $this->redis->run(static fn(\Redis $redis): mixed => $redis->set($lockKey, $token, ['nx', 'ex' => self::SEND_LOCK_SECONDS]));
        if ($locked !== true) {
            throw ServiceException::of(ErrorCode::smsCodeSendTooFast());
        }
        try {
            return $this->createSmsCodeLocked($operator, $tenantId, $mobile, $scene, $ip);
        } finally {
            try {
                $this->redis->run(static fn(\Redis $redis): mixed => $redis->eval(self::UNLOCK_SCRIPT, [$lockKey, $token], 1));
            } catch (\Throwable $e) {
                $this->logger->warning('[createSmsCode][释放签发锁失败]', ['exception' => $e::class]);
            }
        }
    }

    private function createSmsCodeLocked(?int $operator, int $tenantId, string $mobile, int $scene, string $ip): string
    {
        $last = $this->repository->selectLastByMobile($this->conn, $mobile, null);
        $lastScene = $last;
        if ($last !== null && $last->scene !== $scene) {
            $lastScene = $this->repository->selectLastByMobile($this->conn, $mobile, $scene);
        }
        $now = $this->config->now();
        if ($lastScene !== null && self::secondsBetween($lastScene->createTime, $now) < self::SEND_FREQUENCY_SECONDS) {
            throw ServiceException::of(ErrorCode::smsCodeSendTooFast());
        }
        $lastToday = $last !== null && $last->createTime->setTimezone($now->getTimezone())->format('Y-m-d') === $now->format('Y-m-d');
        if ($lastToday && $last->todayIndex >= self::SEND_MAXIMUM_PER_DAY) {
            throw ServiceException::of(ErrorCode::smsCodeExceedSendMaximumQuantityPerDay());
        }
        $dayKey = 'sms_code_send_ip_count:' . $now->format('Ymd') . ':' . $ip;
        if (!$this->tryReserve($dayKey, self::SEND_MAXIMUM_PER_IP_PER_DAY, 86400)) {
            throw ServiceException::of(ErrorCode::smsCodeExceedSendMaximumQuantityPerIpDay());
        }
        $hourKey = 'sms_code_send_ip_hour_count:' . $now->format('YmdH') . ':' . $ip;
        if (!$this->tryReserve($hourKey, self::SEND_MAXIMUM_PER_IP_PER_HOUR, 3600)) {
            $this->release($dayKey);

            throw ServiceException::of(ErrorCode::smsCodeExceedSendMaximumQuantityPerIpHour());
        }
        // String.format("%0" + endCode 的位数 + "d", randomInt(beginCode, endCode + 1))
        $width = strlen((string) $this->config->smsCodeEnd);
        $code = sprintf('%0' . $width . 'd', random_int($this->config->smsCodeBegin, $this->config->smsCodeEnd));
        $this->repository->insert($this->conn, [
            'mobile' => $mobile, 'code' => $code, 'scene' => $scene, 'today_index' => $lastToday ? $last->todayIndex + 1 : 1,
            'create_ip' => $ip, 'used' => 0, 'tenant_id' => $tenantId,
        ], $operator);

        return $code;
    }

    /**
     * SmsCodeServiceImpl#validateSmsCode0：只认该手机号与场景最新的一条（跨租户取，新签发的使其它租户之前的失效，同
     * Java）；签发租户不一致时报不存在，先于过期、已使用与错误次数（其它租户看不到它的状态，也不会耗尽它的错误次数），
     * 租户为 0 的旧行（Java 写入）在任何租户都不通过；再先过期、已使用，然后预占一次校验次数（达到上限报 1_002_014_006），
     * 验证码不对时保留这次次数、对时归还。
     */
    private function validateSmsCode(ConnectionInterface $conn, int $tenantId, string $mobile, string $code, int $scene): SmsCodeDO
    {
        $last = $this->repository->selectLastByMobile($conn, $mobile, $scene);
        if ($last === null || $last->tenantId !== $tenantId) {
            throw ServiceException::of(ErrorCode::smsCodeNotFound());
        }
        if (self::secondsBetween($last->createTime, $this->config->now()) >= self::EXPIRE_SECONDS) {
            throw ServiceException::of(ErrorCode::smsCodeExpired());
        }
        if ($last->used === 1) {
            throw ServiceException::of(ErrorCode::smsCodeUsed());
        }
        $key = 'sms_code_validate_count:' . $last->id;
        if (!$this->tryReserve($key, self::VALIDATE_MAXIMUM_QUANTITY, self::EXPIRE_SECONDS)) {
            throw ServiceException::of(ErrorCode::smsCodeExceedValidateMaximumQuantity());
        }
        if ($last->code !== $code) {
            throw ServiceException::of(ErrorCode::smsCodeNotFound());
        }
        $this->release($key);

        return $last;
    }

    private static function secondsBetween(\DateTimeImmutable $from, \DateTimeImmutable $to): float
    {
        return (float) $to->format('U.u') - (float) $from->format('U.u');
    }

    private function tryReserve(string $key, int $limit, int $timeoutSeconds): bool
    {
        $result = $this->redis->run(static fn(\Redis $redis): mixed => $redis->eval(self::RESERVE_SCRIPT, [$key, (string) $limit, (string) $timeoutSeconds], 1));
        if ($result === false) {
            throw new \RuntimeException('执行 Redis 脚本失败');
        }

        return (int) $result === 1;
    }

    private function release(string $key): void
    {
        $result = $this->redis->run(static fn(\Redis $redis): mixed => $redis->eval(self::RELEASE_SCRIPT, [$key], 1));
        if ($result === false) {
            throw new \RuntimeException('执行 Redis 脚本失败');
        }
    }
}
