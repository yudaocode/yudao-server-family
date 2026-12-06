<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * MimeTypesReader.MinShouldMatchVal：载入 XML 时的占位条件，结束 `<match>` 时换成真正的 MinShouldMatchClause。
 */
final class MinShouldMatchVal implements Clause
{
    public function __construct(public readonly int $val) {}

    public function evaluate(string $data): bool
    {
        throw new \LogicException('filetype: minShouldMatchVal 只是占位，不能求值');
    }

    public function size(): int
    {
        return 0;
    }

    public function toString(): string
    {
        return 'minShouldMatch ' . $this->val;
    }
}
