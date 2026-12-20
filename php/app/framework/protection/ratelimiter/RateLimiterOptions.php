<?php

declare(strict_types=1);

namespace app\framework\protection\ratelimiter;

use app\framework\protection\enums\TimeUnit;

/**
 * 限流配置，对应 Java @RateLimiter 注解的各属性与默认值（每秒 100 次）。
 */
final readonly class RateLimiterOptions
{
    /**
     * @param int $time 限流的时间，默认 1
     * @param TimeUnit $timeUnit 时间单位，默认秒；窗口按整秒计（与 Java toSeconds 一致，不足 1 秒的部分舍去）
     * @param int $count 窗口内允许的次数
     * @param string $message 请求过快的提示，为空时使用 TOO_MANY_REQUESTS 的文案
     * @param RateLimiterKeyResolver $keyResolver Key 解析器，默认全局级别
     * @param string $keyArg 传给表达式解析器的参数
     */
    public function __construct(
        public int $time = 1,
        public TimeUnit $timeUnit = TimeUnit::SECONDS,
        public int $count = 100,
        public string $message = '',
        public RateLimiterKeyResolver $keyResolver = new DefaultRateLimiterKeyResolver(),
        public string $keyArg = '',
    ) {
        if ($timeUnit->toSeconds($time) < 1) {
            throw new \InvalidArgumentException('限流窗口必须至少 1 秒');
        }
        if ($count < 1) {
            throw new \InvalidArgumentException('限流次数必须至少 1');
        }
    }

    /**
     * 窗口长度（秒）。
     */
    public function intervalSeconds(): int
    {
        return $this->timeUnit->toSeconds($this->time);
    }
}
