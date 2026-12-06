<?php

declare(strict_types=1);

namespace app\framework\captcha;

/**
 * 验证码的 Redis 存储：键格式与 Java AJ-Captcha 一致（一级 `RUNNING:CAPTCHA:{token}`，二级
 * `RUNNING:CAPTCHA:second-{密文}`）。一级挑战与二级票据都用 GETDEL 原子取出，只能消费一次。
 */
final class CaptchaStore
{
    public const string PREFIX = 'RUNNING:CAPTCHA:';
    public const string SECOND_PREFIX = 'RUNNING:CAPTCHA:second-';

    /** 一级挑战有效期（AJ-Captcha 默认 2 分钟）。 */
    public const int CHALLENGE_TTL = 120;

    /** 二级票据有效期（AJ-Captcha 默认 3 分钟）。 */
    public const int TICKET_TTL = 180;

    public function __construct(private readonly \Redis $redis) {}

    public function saveChallenge(string $token, string $value): void
    {
        $this->redis->setex(self::PREFIX . $token, self::CHALLENGE_TTL, $value);
    }

    /**
     * 原子取出并删除一级挑战；不存在时为 null。
     */
    public function takeChallenge(string $token): ?string
    {
        $value = $this->redis->rawCommand('GETDEL', self::PREFIX . $token);

        return is_string($value) ? $value : null;
    }

    public function saveTicket(string $verification, string $token): void
    {
        $this->redis->setex(self::SECOND_PREFIX . $verification, self::TICKET_TTL, $token);
    }

    /**
     * 原子取出并删除二级票据；不存在时为 null。
     */
    public function takeTicket(string $verification): ?string
    {
        $value = $this->redis->rawCommand('GETDEL', self::SECOND_PREFIX . $verification);

        return is_string($value) ? $value : null;
    }
}
