<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 Clause：对文件头部字节求值的匹配条件。
 */
interface Clause
{
    public function evaluate(string $data): bool;

    public function size(): int;

    public function toString(): string;
}
