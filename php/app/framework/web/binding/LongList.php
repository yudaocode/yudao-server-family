<?php

declare(strict_types=1);

namespace app\framework\web\binding;

/**
 * `@RequestParam List<Long>` 的转换结果。Spring 把去空白后为空的段转成 null 成员，各接口在 Java 里对 null 成员的结果
 * 不同（按条件匹配不到行、校验时报不存在、写库时系统异常），由调用方按接口处理。
 */
final readonly class LongList
{
    /**
     * @param list<int> $values 非 null 成员，保持原顺序
     * @param int $nullAt 第一个 null 成员之前的非 null 成员个数；没有 null 成员时为 -1
     */
    public function __construct(
        public array $values,
        public int $nullAt = -1,
    ) {}

    public function hasNull(): bool
    {
        return $this->nullAt >= 0;
    }

    /**
     * 第一个 null 成员之前的非 null 成员（Java 按顺序逐个校验时，遇到 null 之前会校验的部分）。
     *
     * @return list<int>
     */
    public function beforeNull(): array
    {
        return $this->nullAt < 0 ? $this->values : array_slice($this->values, 0, $this->nullAt);
    }
}
