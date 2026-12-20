<?php

declare(strict_types=1);

namespace tests\Unit\framework\protection;

/**
 * 单测用的内存 Redis：实现幂等用到的 SET NX PX 与 DEL，并记录限流脚本的 EVAL 调用（Lua 本身由集成测试在真 Redis 上验证）。
 */
final class ProtectionMemoryRedis extends \Redis
{
    /** @var array<string, int> 键 → 过期毫秒 */
    public array $data = [];

    /** @var list<array{script: string, keys: list<string>, args: list<string>}> */
    public array $evals = [];

    /** 下一次 EVAL 的返回值。 */
    public mixed $evalResult = 0;

    public function __construct() {}

    /**
     * @param array<array-key, mixed> $options
     */
    public function set(string $key, mixed $value, mixed $options = null): bool
    {
        if (!is_array($options) || !in_array('nx', $options, true) || !is_int($options['px'] ?? null)) {
            throw new \LogicException('ProtectionMemoryRedis 只支持 SET NX PX');
        }
        if (isset($this->data[$key])) {
            return false;
        }
        $this->data[$key] = $options['px'];

        return true;
    }

    /**
     * @param array<array-key, string>|string $key
     */
    public function del(array|string $key, string ...$other_keys): int
    {
        $deleted = 0;
        foreach ([...(array) $key, ...$other_keys] as $name) {
            if (isset($this->data[$name])) {
                unset($this->data[$name]);
                $deleted++;
            }
        }

        return $deleted;
    }

    /**
     * @param array<array-key, mixed> $args
     */
    public function eval(string $script, array $args = [], int $num_keys = 0): mixed
    {
        $strings = array_values(array_map(static fn(mixed $arg): string => is_scalar($arg) ? (string) $arg : '', $args));
        $this->evals[] = [
            'script' => $script,
            'keys' => array_slice($strings, 0, $num_keys),
            'args' => array_slice($strings, $num_keys),
        ];

        return $this->evalResult;
    }
}
