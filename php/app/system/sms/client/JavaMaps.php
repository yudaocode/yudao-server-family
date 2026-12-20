<?php

declare(strict_types=1);

namespace app\system\sms\client;

use app\framework\apilog\StringUtils;

/**
 * 模板参数在 Java 里经过的 Map 的遍历顺序（同 Go `hashMapEntries`、`linkedMapEntries`）。参数是有序的 [键, 值] 列表，
 * 值是 Jackson 读到的 Object（NotifyJson 的值表示）。
 */
final class JavaMaps
{
    /**
     * java.util.HashMap<String, V> 的遍历顺序：初始容量 16、负载因子 0.75，put 在桶尾追加，键已存在时原地替换值，扩容时
     * 每个桶按原顺序拆成低位、高位两个桶。不实现红黑树化（桶内达到 8 个且容量不小于 64 才会发生，模板参数碰不到）。
     * 用于 Hutool CollStreamUtil.toMap（重复的键在原位置换成后面的值）与 Jackson 写出 HashMap。
     *
     * @param list<array{0: string, 1: mixed}> $entries
     * @return list<array{0: string, 1: mixed}>
     */
    public static function hashMapOrder(array $entries): array
    {
        /** @var list<list<array{0: string, 1: mixed, 2: int}>> $table */
        $table = array_fill(0, 16, []);
        $threshold = 12;
        $size = 0;
        foreach ($entries as [$key, $value]) {
            $hash = StringUtils::hashCode($key);
            $hash ^= $hash >> 16;
            $index = $hash & (count($table) - 1);
            foreach ($table[$index] as $i => $entry) {
                if ($entry[0] === $key) {
                    $table[$index][$i][1] = $value;
                    continue 2;
                }
            }
            $table[$index][] = [$key, $value, $hash];
            if (++$size > $threshold) {
                $capacity = count($table) * 2;
                $resized = array_fill(0, $capacity, []);
                foreach ($table as $bucket) {
                    foreach ($bucket as $entry) {
                        $resized[$entry[2] & ($capacity - 1)][] = $entry;
                    }
                }
                $table = $resized;
                $threshold *= 2;
            }
        }
        $ordered = [];
        foreach ($table as $bucket) {
            foreach ($bucket as $entry) {
                $ordered[] = [$entry[0], $entry[1]];
            }
        }

        return $ordered;
    }

    /**
     * yudao MapUtils.convertMap 得到的 LinkedHashMap 的遍历顺序：重复的键保留第一次出现的位置、取最后的值。
     *
     * @param list<array{0: string, 1: mixed}> $entries
     * @return list<array{0: string, 1: mixed}>
     */
    public static function linkedMapOrder(array $entries): array
    {
        $keys = [];
        $values = [];
        foreach ($entries as [$key, $value]) {
            if (!array_key_exists($key, $values)) {
                $keys[] = $key;
            }
            $values[$key] = $value;
        }

        return array_map(static fn(string $key): array => [$key, $values[$key]], $keys);
    }
}
