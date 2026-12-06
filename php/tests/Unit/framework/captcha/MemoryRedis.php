<?php

declare(strict_types=1);

namespace tests\Unit\framework\captcha;

/**
 * 单测用的内存 Redis：只实现 CaptchaStore 用到的 SETEX 与 GETDEL，不连接服务器。真实 Redis 由 E2E 覆盖。
 */
final class MemoryRedis extends \Redis
{
    /** @var array<string, array{0: string, 1: int}> 键 → [值, TTL] */
    public array $data = [];

    /** 为 true 时 SETEX 返回 false（模拟没有确认写入）。 */
    public bool $failWrites = false;

    /** 收到的命令数。 */
    public int $commands = 0;

    public function __construct() {}

    public function setex(string $key, int $expire, mixed $value): bool
    {
        $this->commands++;
        if ($this->failWrites) {
            return false;
        }
        $this->data[$key] = [(string) $value, $expire];

        return true;
    }

    public function rawCommand(string $command, mixed ...$args): mixed
    {
        $this->commands++;
        if (strtoupper($command) !== 'GETDEL' || !isset($args[0]) || !is_string($args[0])) {
            throw new \LogicException('MemoryRedis 不支持 ' . $command);
        }
        $value = $this->data[$args[0]][0] ?? false;
        unset($this->data[$args[0]]);

        return $value;
    }
}
