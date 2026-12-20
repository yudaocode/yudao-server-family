<?php

declare(strict_types=1);

namespace app\framework\common\pojo;

/**
 * Java PageResult：字段顺序与 Jackson 输出一致（list、total），空列表输出 []。
 */
final class PageResult
{
    /**
     * @template S
     * @param list<S> $rows
     * @param \Closure(S): mixed $convert
     * @return array{list: list<mixed>, total: int}
     */
    public static function of(int $total, array $rows, \Closure $convert): array
    {
        return ['list' => array_map($convert, $rows), 'total' => $total];
    }

    /**
     * @return array{list: list<mixed>, total: int}
     */
    public static function empty(): array
    {
        return ['list' => [], 'total' => 0];
    }
}
