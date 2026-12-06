<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 Magic：某个类型的一条 magic 规则，带优先级。
 */
final class Magic
{
    public readonly string $str;

    public function __construct(
        public readonly MimeType $typ,
        public readonly int $priority,
        public readonly Clause $clause,
    ) {
        $this->str = '[' . $priority . '/' . $clause->toString() . ']';
    }

    public function evaluate(string $data): bool
    {
        return $this->clause->evaluate($data);
    }

    public function size(): int
    {
        return $this->clause->size();
    }

    /**
     * Magic.compareTo：优先级高的在前，其次长度大的在前，再按类型名、描述串倒序。
     */
    public static function compare(self $a, self $o): int
    {
        $diff = $o->priority - $a->priority;
        if ($diff === 0) {
            $diff = $o->size() - $a->size();
        }
        if ($diff === 0) {
            $diff = JavaStrings::compare($o->typ->name(), $a->typ->name());
        }
        if ($diff === 0) {
            $diff = JavaStrings::compare($o->str, $a->str);
        }

        return $diff;
    }
}
