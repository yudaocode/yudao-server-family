<?php

declare(strict_types=1);

namespace app\infra\codegen\meta;

/**
 * 数据库表的一个字段，对应 MyBatis Plus Generator TableField 里代码生成用到的部分。
 */
final readonly class DbField
{
    /**
     * @param string $jdbcType JdbcType#name()，如 BIGINT、VARCHAR
     * @param string $javaType DbColumnType#getType()，如 Long、String
     */
    public function __construct(
        public string $name,
        public string $jdbcType,
        public string $javaType,
        public string $propertyName,
        public bool $nullable,
        public bool $keyFlag,
        public string $comment,
    ) {}
}
