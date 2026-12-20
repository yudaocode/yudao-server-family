<?php

declare(strict_types=1);

namespace app\framework\protection\idempotent;

use app\framework\protection\enums\TimeUnit;

/**
 * 幂等配置，对应 Java @Idempotent 注解的各属性与默认值。
 *
 * PHP 没有 AOP，注解换成这个值对象，由调用方（控制器、服务）持有并传给 Idempotent#run。
 */
final readonly class IdempotentOptions
{
    public const string DEFAULT_MESSAGE = '重复请求，请稍后重试';

    /**
     * @param int $timeout 幂等的超时时间，默认 1 秒；超过它请求还是会进来
     * @param TimeUnit $timeUnit 时间单位，默认秒
     * @param string $message 正在执行中的提示
     * @param IdempotentKeyResolver $keyResolver Key 解析器，默认全局级别
     * @param string $keyArg 传给表达式解析器的参数
     * @param bool $deleteKeyWhenException 发生异常时删除 Key，避免业务失败后下次请求无法执行
     */
    public function __construct(
        public int $timeout = 1,
        public TimeUnit $timeUnit = TimeUnit::SECONDS,
        public string $message = self::DEFAULT_MESSAGE,
        public IdempotentKeyResolver $keyResolver = new DefaultIdempotentKeyResolver(),
        public string $keyArg = '',
        public bool $deleteKeyWhenException = true,
    ) {
        if ($timeUnit->toMillis($timeout) < 1) {
            throw new \InvalidArgumentException('幂等超时时间必须至少 1 毫秒');
        }
    }
}
