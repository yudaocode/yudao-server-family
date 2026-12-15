<?php

declare(strict_types=1);

namespace app\system\job;

/**
 * `new ConcurrentHashMap<Long, ?>()` 单线程依次 put 互不相同的键后 keySet 的遍历顺序（照 Go `system/job/chm.go`，
 * 按 JDK 17 源码模拟）：
 * - 链表尾部追加；放入后链表原有节点数达到 8 且表长不足 64 时 tryPresize(n << 1)，表长已到 64 时转为树（first 链保持
 *   原顺序，之后新节点放在 first 链头部）；
 * - 元素个数达到 sizeCtl 时 transfer：每个桶找出 lastRun 原样搬走，其余节点逐个插到对应新链表的头部；树桶按 first 链
 *   顺序拆分，不超过 6 个节点时退回链表；
 * - 遍历按桶下标升序，桶内按链表（树桶按 first 链）顺序。
 *
 * Java DemoJob 由 parallelStream 并行写入，桶内顺序取决于写入先后；这里按键的升序依次放入，只有放入顺序相同时才一致。
 */
final class ConcurrentHashMapOrder
{
    private const int TREEIFY_THRESHOLD = 8;
    private const int UNTREEIFY_THRESHOLD = 6;
    private const int MIN_TREEIFY_CAPACITY = 64;
    private const int MAXIMUM_CAPACITY = 1 << 30;
    private const int DEFAULT_CAPACITY = 16;

    /** @var array<int, array{tree: bool, nodes: list<array{0: int, 1: int}>}|null> */
    private array $bins = [];
    private int $count = 0;
    private int $sizeCtl = 0;

    private function __construct() {}

    /**
     * @param list<int> $keys 互不相同的 long 键，按放入的先后
     * @return list<int>
     */
    public static function of(array $keys): array
    {
        $map = new self();
        foreach ($keys as $key) {
            $map->put($key);
        }
        $result = [];
        foreach ($map->bins as $bin) {
            foreach ($bin['nodes'] ?? [] as $node) {
                $result[] = $node[1];
            }
        }

        return $result;
    }

    /**
     * Long#hashCode（`(int) (v ^ (v >>> 32))`）再按 ConcurrentHashMap#spread（`(h ^ (h >>> 16)) & HASH_BITS`）。
     */
    public static function spread(int $key): int
    {
        $h = ($key ^ (($key >> 32) & 0xFFFFFFFF)) & 0xFFFFFFFF;

        return ($h ^ ($h >> 16)) & 0x7FFFFFFF;
    }

    private function put(int $key): void
    {
        if ($this->bins === []) {
            // initTable：无参构造的 sizeCtl 为 0，取 DEFAULT_CAPACITY，阈值 0.75n
            $this->bins = array_fill(0, self::DEFAULT_CAPACITY, null);
            $this->sizeCtl = self::DEFAULT_CAPACITY - (self::DEFAULT_CAPACITY >> 2);
        }
        $hash = self::spread($key);
        $index = (count($this->bins) - 1) & $hash;
        $bin = $this->bins[$index];
        $binCount = 0;
        if ($bin === null) {
            $this->bins[$index] = ['tree' => false, 'nodes' => [[$hash, $key]]];
        } elseif ($bin['tree']) {
            // TreeBin#putTreeVal：新节点成为 first
            array_unshift($bin['nodes'], [$hash, $key]);
            $this->bins[$index] = $bin;
            $binCount = 2;
        } else {
            $binCount = count($bin['nodes']);
            $bin['nodes'][] = [$hash, $key];
            $this->bins[$index] = $bin;
        }
        if ($binCount >= self::TREEIFY_THRESHOLD) {
            $this->treeifyBin($index);
        }
        // addCount：元素数达到 sizeCtl 时扩容，直到低于阈值
        $this->count++;
        while ($this->count >= $this->sizeCtl && count($this->bins) < self::MAXIMUM_CAPACITY) {
            $this->transfer();
        }
    }

    private function treeifyBin(int $index): void
    {
        $n = count($this->bins);
        if ($n < self::MIN_TREEIFY_CAPACITY) {
            // tryPresize(n << 1)
            $size = $n << 1;
            $c = self::tableSizeFor($size + ($size >> 1) + 1);
            while ($c > $this->sizeCtl && count($this->bins) < self::MAXIMUM_CAPACITY) {
                $this->transfer();
            }

            return;
        }
        $bin = $this->bins[$index];
        if ($bin !== null && !$bin['tree']) {
            $bin['tree'] = true; // TreeBin(hd)：first 链保持链表顺序
            $this->bins[$index] = $bin;
        }
    }

    private function transfer(): void
    {
        $n = count($this->bins);
        $next = array_fill(0, $n << 1, null);
        foreach ($this->bins as $i => $bin) {
            if ($bin === null) {
                continue;
            }
            $lo = [];
            $hi = [];
            $nodes = $bin['nodes'];
            if ($bin['tree']) {
                foreach ($nodes as $node) {
                    if (($node[0] & $n) === 0) {
                        $lo[] = $node;
                    } else {
                        $hi[] = $node;
                    }
                }
                $next[$i] = $lo === [] ? null : ['tree' => count($lo) > self::UNTREEIFY_THRESHOLD, 'nodes' => $lo];
                $next[$i + $n] = $hi === [] ? null : ['tree' => count($hi) > self::UNTREEIFY_THRESHOLD, 'nodes' => $hi];
                continue;
            }
            $runBit = $nodes[0][0] & $n;
            $lastRun = 0;
            $total = count($nodes);
            for ($j = 1; $j < $total; $j++) {
                $bit = $nodes[$j][0] & $n;
                if ($bit !== $runBit) {
                    $runBit = $bit;
                    $lastRun = $j;
                }
            }
            if ($runBit === 0) {
                $lo = array_slice($nodes, $lastRun);
            } else {
                $hi = array_slice($nodes, $lastRun);
            }
            for ($j = 0; $j < $lastRun; $j++) {
                if (($nodes[$j][0] & $n) === 0) {
                    array_unshift($lo, $nodes[$j]);
                } else {
                    array_unshift($hi, $nodes[$j]);
                }
            }
            $next[$i] = $lo === [] ? null : ['tree' => false, 'nodes' => $lo];
            $next[$i + $n] = $hi === [] ? null : ['tree' => false, 'nodes' => $hi];
        }
        $this->bins = $next;
        $this->sizeCtl = ($n << 1) - ($n >> 1);
    }

    private static function tableSizeFor(int $c): int
    {
        $n = 1;
        while ($n < $c && $n < self::MAXIMUM_CAPACITY) {
            $n <<= 1;
        }

        return $n;
    }
}
