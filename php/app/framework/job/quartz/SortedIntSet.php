<?php

declare(strict_types=1);

namespace app\framework\job\quartz;

/**
 * Java TreeSet<Integer> 用到的操作，按升序保存在列表里。
 *
 * @internal 只供本目录使用
 */
final class SortedIntSet
{
    /** @var list<int> */
    public array $values = [];

    public function add(int $v): void
    {
        $i = $this->search($v);
        if (($this->values[$i] ?? null) !== $v) {
            array_splice($this->values, $i, 0, [$v]);
        }
    }

    public function contains(int $v): bool
    {
        return ($this->values[$this->search($v)] ?? null) === $v;
    }

    public function isEmpty(): bool
    {
        return $this->values === [];
    }

    /**
     * @throws JavaRuntimeError
     */
    public function first(): int
    {
        if ($this->values === []) {
            throw new JavaRuntimeError('NoSuchElementException');
        }

        return $this->values[0];
    }

    /**
     * @throws JavaRuntimeError
     */
    public function last(): int
    {
        if ($this->values === []) {
            throw new JavaRuntimeError('NoSuchElementException');
        }

        return $this->values[count($this->values) - 1];
    }

    /** 不小于 v 的最小值（tailSet(v).first()），没有时为 null。 */
    public function ceiling(int $v): ?int
    {
        return $this->values[$this->search($v)] ?? null;
    }

    /** 第一个不小于 v 的下标。 */
    private function search(int $v): int
    {
        $lo = 0;
        $hi = count($this->values);
        while ($lo < $hi) {
            $mid = ($lo + $hi) >> 1;
            if ($this->values[$mid] < $v) {
                $lo = $mid + 1;
            } else {
                $hi = $mid;
            }
        }

        return $lo;
    }
}
