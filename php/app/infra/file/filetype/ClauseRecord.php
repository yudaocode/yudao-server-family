<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * MimeTypesReader.ClauseRecord：载入 XML 时嵌套 `<match>` 的栈记录。
 */
final class ClauseRecord
{
    /** @var list<Clause> */
    public array $subclauses = [];

    public function __construct(
        public readonly ?ClauseRecord $parent,
        public ?Clause $clause,
    ) {}
}
