<?php

declare(strict_types=1);

namespace tests\Unit\system\social;

use app\system\social\provider\SocialStateStore;

/**
 * 内存版 state 存储，语义同 RedisSocialStateStore：值一致才删除并通过，不一致不消耗。
 */
final class MemoryStateStore implements SocialStateStore
{
    /** @var array<string, string> */
    public array $data = [];

    public function save(string $state, string $binding): void
    {
        $this->data[$state] = $binding;
    }

    public function consume(string $state, string $binding): bool
    {
        if (($this->data[$state] ?? null) !== $binding) {
            return false;
        }
        unset($this->data[$state]);

        return true;
    }
}
