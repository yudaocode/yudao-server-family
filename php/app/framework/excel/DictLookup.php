<?php

declare(strict_types=1);

namespace app\framework\excel;

/**
 * Excel 字典列的数据来源（Java DictFrameworkUtils，业务层实现）：某个字典类型全部状态的数据，按 sort 排序后取第一条匹配。
 */
interface DictLookup
{
    /**
     * 字典值对应的标签；该类型下没有这个值时为 null。
     */
    public function label(string $dictType, string $value): ?string;

    /**
     * 字典标签对应的值；该类型下没有这个标签时为 null。
     */
    public function value(string $dictType, string $label): ?string;
}
