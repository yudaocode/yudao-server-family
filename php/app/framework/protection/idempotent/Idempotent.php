<?php

declare(strict_types=1);

namespace app\framework\protection\idempotent;

use app\framework\common\exception\GlobalErrorCode;
use app\framework\common\exception\ServiceException;
use app\framework\protection\KeyContext;
use Psr\Log\LoggerInterface;

/**
 * 幂等，对应 Java IdempotentAspect（环绕 @Idempotent 方法）。
 *
 * PHP 没有 AOP，也不靠属性加反射自动拦截（需要接管调用，反而更隐蔽），而是由调用方显式包一层：
 *
 *     $result = $idempotent->run(new IdempotentOptions(timeout: 5), new KeyContext(self::class . '::create', [$req]), fn() => $this->create($req));
 *
 * 流程与 Java 一致：解析 Key，SET NX 加锁；失败抛 ServiceException(900, options.message)；成功则执行 $body，
 * 抛出异常且 deleteKeyWhenException 为 true 时删除 Key 再原样抛出。成功执行不删除 Key（到期自然失效）。
 */
final class Idempotent
{
    public function __construct(
        private readonly IdempotentRedisDAO $dao,
        private readonly ?LoggerInterface $logger = null,
    ) {}

    /**
     * @template T
     * @param \Closure(): T $body
     * @return T
     */
    public function run(IdempotentOptions $options, KeyContext $context, \Closure $body): mixed
    {
        $key = $options->keyResolver->resolve($context, $options);

        // 1. 锁定 Key
        $success = $this->dao->setIfAbsent($key, $options->timeUnit->toMillis($options->timeout));
        if (!$success) {
            $this->logger?->info('[idempotent][方法(' . $context->method . ') 存在重复请求]');

            throw ServiceException::raw(GlobalErrorCode::repeatedRequests()->code, $options->message);
        }

        // 2. 执行逻辑
        try {
            return $body();
        } catch (\Throwable $throwable) {
            // 3. 异常时删除 Key（参考美团 GTIS 思路）
            if ($options->deleteKeyWhenException) {
                $this->deleteQuietly($key);
            }

            throw $throwable;
        }
    }

    /**
     * 与 Java 的差异：删除 Key 失败（Redis 故障）只记日志，不覆盖业务异常。
     */
    private function deleteQuietly(string $key): void
    {
        try {
            $this->dao->delete($key);
        } catch (\Throwable $e) {
            $this->logger?->warning('[idempotent][删除幂等 Key 失败：' . $e->getMessage() . ']');
        }
    }
}
