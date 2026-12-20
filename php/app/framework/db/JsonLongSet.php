<?php

declare(strict_types=1);

namespace app\framework\db;

/**
 * Java `Set<Long>` + MyBatis-Plus JacksonTypeHandler 的列：库里存 JSON 数组文本（如 `[1,2]`）。
 *
 * NULL 与空白文本读成 null（AbstractJsonTypeHandler 对 StringUtils.isBlank 的文本返回 null），`[]` 读成空集合；读取与
 * 写入都按 Java HashSet 的遍历顺序去重排列（hashSetOrder，同 Go `db.HashSetOrder`）。
 */
final class JsonLongSet
{
    /**
     * @return list<int>|null
     */
    public static function decode(?string $text): ?array
    {
        if ($text === null || !Db::hasText($text)) {
            return null;
        }
        $values = json_decode($text, true, 16, JSON_THROW_ON_ERROR);
        if (!is_array($values)) {
            throw new \UnexpectedValueException('Set<Long> 列不是 JSON 数组');
        }
        $ids = [];
        foreach ($values as $value) {
            if ($value !== null) {
                $ids[] = (int) $value;
            }
        }

        return self::hashSetOrder($ids);
    }

    /**
     * 同 decode，但保留 null 成员（Java HashSet 允许一个 null，hashCode 为 0、落在 0 号桶）。Java 照原样读出、展示，用到时
     * 才失败的列（租户套餐的 menu_ids 写关联表、角色的 data_scope_dept_ids 拼数据权限条件）。
     *
     * @return list<int|null>|null
     */
    public static function decodeKeepNull(?string $text): ?array
    {
        if ($text === null || !Db::hasText($text)) {
            return null;
        }
        $values = json_decode($text, true, 16, JSON_THROW_ON_ERROR);
        if (!is_array($values)) {
            throw new \UnexpectedValueException('Set<Long> 列不是 JSON 数组');
        }

        return self::hashSetOrder(array_values(array_map(static fn(mixed $value): ?int => $value === null ? null : (int) $value, $values)));
    }

    /**
     * null 成员照写（Java JacksonTypeHandler 把 HashSet 里的 null 写成 `null`）。
     *
     * @param list<int|null>|null $ids
     */
    public static function encode(?array $ids): ?string
    {
        return $ids === null ? null : json_encode(self::hashSetOrder($ids), JSON_THROW_ON_ERROR);
    }

    /**
     * 按 Java `new HashSet<Long>()` 逐个 add 后的遍历顺序返回去重后的编号：桶下标为 `spread(Long#hashCode) & (容量-1)`，
     * 同桶按插入顺序；容量从 16 起，元素数超过容量的 0.75 时翻倍。同一个桶放到第 9 个元素时 Java 的提前扩容与树化不模拟
     * （同 Go 的已知边界）。null 成员按 HashMap#hash(null) = 0 放进 0 号桶。
     *
     * @template T of int|null
     * @param list<T> $values
     * @return list<T>
     */
    public static function hashSetOrder(array $values): array
    {
        $unique = [];
        $seen = [];
        foreach ($values as $value) {
            $key = $value === null ? 'null' : (string) $value;
            if (!isset($seen[$key])) {
                $seen[$key] = true;
                $unique[] = $value;
            }
        }
        $capacity = 16;
        while (count($unique) > intdiv($capacity * 3, 4)) {
            $capacity *= 2;
        }
        $mask = $capacity - 1;
        $buckets = [];
        foreach ($unique as $index => $value) {
            $hash = $value === null ? 0 : ($value ^ (($value >> 32) & 0xFFFFFFFF)) & 0xFFFFFFFF;
            $buckets[] = [(($hash ^ ($hash >> 16)) & $mask), $index, $value];
        }
        usort($buckets, static fn(array $a, array $b): int => [$a[0], $a[1]] <=> [$b[0], $b[1]]);

        return array_map(static fn(array $item): mixed => $item[2], $buckets);
    }
}
