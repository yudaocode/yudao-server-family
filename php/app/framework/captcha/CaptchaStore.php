<?php

declare(strict_types=1);

namespace app\framework\captcha;

use app\framework\redis\RedisConnection;

/**
 * 验证码的 Redis 存储：键格式与 Java AJ-Captcha 一致（一级 `RUNNING:CAPTCHA:{token}`，二级
 * `RUNNING:CAPTCHA:second-{密文}`）。一级挑战与二级票据都用 GETDEL 原子取出，只能消费一次。
 *
 * 验证码离不开 Redis：连接或命令失败、写入没有确认时抛异常，按系统异常返回（Java AJ-Captcha 的 Redis 缓存同样直接抛出）。
 */
final class CaptchaStore
{
    public const string PREFIX = 'RUNNING:CAPTCHA:';
    public const string SECOND_PREFIX = 'RUNNING:CAPTCHA:second-';

    /** 一级挑战有效期（AJ-Captcha 默认 2 分钟）。 */
    public const int CHALLENGE_TTL = 120;

    /** 二级票据有效期（AJ-Captcha 默认 3 分钟）。 */
    public const int TICKET_TTL = 180;

    /** 二级票据（AES 密文的 Base64）的长度上限：正常票据不到 200 字节，超长的不查 Redis、直接按不存在处理。 */
    public const int MAX_VERIFICATION_BYTES = 512;

    public function __construct(private readonly RedisConnection $redis) {}

    public function saveChallenge(string $token, string $value): void
    {
        $this->set(self::PREFIX . $token, self::CHALLENGE_TTL, $value);
    }

    /**
     * 原子取出并删除一级挑战；不存在时为 null。
     */
    public function takeChallenge(string $token): ?string
    {
        return $this->getDel(self::PREFIX . $token);
    }

    public function saveTicket(string $verification, string $token): void
    {
        $this->set(self::SECOND_PREFIX . $verification, self::TICKET_TTL, $token);
    }

    /**
     * 原子取出并删除二级票据；不存在时为 null。
     */
    public function takeTicket(string $verification): ?string
    {
        if (strlen($verification) > self::MAX_VERIFICATION_BYTES) {
            return null;
        }

        return $this->getDel(self::SECOND_PREFIX . $verification);
    }

    private function set(string $key, int $ttl, string $value): void
    {
        $saved = $this->redis->run(static fn(\Redis $redis): mixed => $redis->setex($key, $ttl, $value));
        if ($saved !== true) {
            throw new \RuntimeException('写入验证码失败');
        }
    }

    private function getDel(string $key): ?string
    {
        $value = $this->redis->run(static fn(\Redis $redis): mixed => $redis->rawCommand('GETDEL', $key));

        return is_string($value) ? $value : null;
    }
}
