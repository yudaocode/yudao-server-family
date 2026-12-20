<?php

declare(strict_types=1);

namespace app\infra\codegen\meta;

/**
 * 数据库表（名称、注释）与字段，对应 Generator TableInfo。列表时不读取字段（fields 为空）。
 */
final readonly class DbTableInfo
{
    /**
     * @param list<DbField> $fields
     */
    public function __construct(
        public string $name,
        public string $comment,
        public bool $havePrimaryKey = false,
        public array $fields = [],
    ) {}
}
