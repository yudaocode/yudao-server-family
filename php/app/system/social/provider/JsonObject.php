<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 社交平台响应里的 JSON 对象（SocialJson 解析得到）。用独立类型与空数组区分，键在 PHP 数组里可能变成整数，取用时按字符串。
 */
final class JsonObject
{
    /**
     * @param array<array-key, mixed> $entries
     */
    public function __construct(public array $entries = []) {}

    public function has(string $key): bool
    {
        return array_key_exists($key, $this->entries);
    }

    public function get(string $key): mixed
    {
        return $this->entries[$key] ?? null;
    }
}
