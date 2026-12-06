<?php

declare(strict_types=1);

namespace app\framework\operatelog;

/**
 * `@DiffLogField` 的字段差异文案（mzt-biz-log 3.0.6 默认模板，项目没有覆盖 `mzt.log.record`，同 Go `operatelog.Diff`）：
 * - 修改：`【字段】从【旧】修改为【新】`；旧值为 null：`【字段】从【空】修改为【新】`；新值为 null：`删除了【字段】：【旧】`；
 * - 集合：`【字段】添加了【a，b】`、`【字段】删除了【x】`、`【字段】添加了【a】删除了【x】`；
 * - 字段之间用 `；` 分隔，按 Java 属性名的字母序（java-object-diff 按 Introspector 遍历）。
 */
final class LogDiff
{
    /** @var list<array{property: string, name: string, scalar: bool, old: ?string, new: ?string, oldShown: string, newShown: string, added: list<string>, removed: list<string>}> */
    private array $entries = [];

    /**
     * 普通字段：old、new 是原始值（用于比较），按原样显示；null 表示 null。
     */
    public function scalar(string $property, string $name, ?string $old, ?string $new): self
    {
        return $this->scalarShown($property, $name, $old, $new, $old ?? '', $new ?? '');
    }

    /**
     * 带解析函数的字段（如部门编号显示为部门名）：比较原始值，显示解析后的值。
     */
    public function scalarShown(string $property, string $name, ?string $old, ?string $new, string $oldShown, string $newShown): self
    {
        $this->entries[] = [
            'property' => $property, 'name' => $name, 'scalar' => true, 'old' => $old, 'new' => $new,
            'oldShown' => $oldShown, 'newShown' => $newShown, 'added' => [], 'removed' => [],
        ];

        return $this;
    }

    /**
     * 集合字段：added、removed 是已解析的显示值。
     *
     * @param list<string> $added
     * @param list<string> $removed
     */
    public function set(string $property, string $name, array $added, array $removed): self
    {
        $this->entries[] = [
            'property' => $property, 'name' => $name, 'scalar' => false, 'old' => null, 'new' => null,
            'oldShown' => '', 'newShown' => '', 'added' => $added, 'removed' => $removed,
        ];

        return $this;
    }

    public function __toString(): string
    {
        $entries = $this->entries;
        // 稳定排序：属性名按 UTF-16 码元比较（属性名都是 ASCII，与字节序一致）
        usort($entries, static fn(array $a, array $b): int => strcmp($a['property'], $b['property']));
        $parts = [];
        foreach ($entries as $entry) {
            if ($entry['scalar']) {
                if ($entry['old'] === $entry['new']) {
                    continue;
                }
                $parts[] = match (true) {
                    $entry['old'] === null => '【' . $entry['name'] . '】从【空】修改为【' . $entry['newShown'] . '】',
                    $entry['new'] === null => '删除了【' . $entry['name'] . '】：【' . $entry['oldShown'] . '】',
                    default => '【' . $entry['name'] . '】从【' . $entry['oldShown'] . '】修改为【' . $entry['newShown'] . '】',
                };
                continue;
            }
            // LogRecordProperties#formatList 按拼好的文本判断是否为空
            $added = self::listContent($entry['added']);
            $removed = self::listContent($entry['removed']);
            if ($added !== '' && $removed !== '') {
                $parts[] = '【' . $entry['name'] . '】添加了【' . $added . '】删除了【' . $removed . '】';
            } elseif ($added !== '') {
                $parts[] = '【' . $entry['name'] . '】添加了【' . $added . '】';
            } elseif ($removed !== '') {
                $parts[] = '【' . $entry['name'] . '】删除了【' . $removed . '】';
            }
        }

        return implode('；', $parts);
    }

    /**
     * DefaultDiffItemsToLogContentService#listToContent：元素后各接一个 `，`，再去掉末尾的一个。
     *
     * @param list<string> $items
     */
    private static function listContent(array $items): string
    {
        $text = '';
        foreach ($items as $item) {
            $text .= $item . '，';
        }

        return str_ends_with($text, '，') ? substr($text, 0, -strlen('，')) : $text;
    }
}
