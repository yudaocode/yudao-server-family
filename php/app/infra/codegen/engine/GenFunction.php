<?php

declare(strict_types=1);

namespace app\infra\codegen\engine;

/**
 * 菜单 SQL 的一个按钮（sql.vm 的 functionNames、functionOps）。
 */
final readonly class GenFunction
{
    public function __construct(
        public string $name,
        public string $op,
        public int $count,
    ) {}
}
