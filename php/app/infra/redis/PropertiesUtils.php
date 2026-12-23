<?php

declare(strict_types=1);

namespace app\infra\redis;

/**
 * JDK 17 java.util.Properties 的 load(Reader) 与遍历顺序（同 Go `framework/common/util/properties`）。
 *
 * Spring Data Redis 把 INFO 的文本按 Properties#load 解析（Converters#toProperties），Jackson 序列化 Properties 与
 * RedisConvert 的 forEach 都按底层 ConcurrentHashMap(8) 的遍历顺序。这里移植 Properties.LineReader、loadConvert 与
 * load0，再按单线程 put 模拟 ConcurrentHashMap 的建表、扩容（transfer 的 lastRun 拆分）、树化（treeifyBin、
 * tryPresize）与 TreeBin 的插入，得到同样的遍历顺序。对照 JDK 17.0.17 实跑的探针结果
 * （`tests/fixtures/infra/redis/javaprops/`，取自 Go testdata）。
 *
 * 文本按 UTF-16 码元处理（与 Java char 一致）；Redis INFO 是 ASCII。
 */
final class PropertiesUtils
{
    private const int TREEIFY_THRESHOLD = 8;
    private const int UNTREEIFY_THRESHOLD = 6;
    private const int MIN_TREEIFY_CAPACITY = 64;
    private const int MAXIMUM_CAPACITY = 1 << 30;
    private const int DEFAULT_CAPACITY = 16;

    /** @var array<int, array{tree: bool, nodes: list<array{0: int, 1: string, 2: string}>}|null> */
    private array $bins = [];
    private int $count = 0;
    private int $sizeCtl;

    /** @var list<int> */
    private array $in;
    private int $off = 0;

    /**
     * @param list<int> $units
     */
    private function __construct(array $units)
    {
        $this->in = $units;
        // ConcurrentHashMap(8)：sizeCtl = tableSizeFor((long)(1.0 + 8 / 0.75f)) = 16
        $this->sizeCtl = self::tableSizeFor((int) (1.0 + 8 / 0.75));
    }

    /**
     * 按 Properties#load 解析，返回按 Properties 遍历顺序排列的键值（同一个键后写的值覆盖、位置不变）。
     * `\uXXXX` 不完整或含非十六进制字符时抛 \InvalidArgumentException（Java「Malformed \uxxxx encoding.」）。
     *
     * @return list<array{0: string, 1: string}>
     */
    public static function load(string $text): array
    {
        $properties = new self(self::toUnits($text));
        while (($line = $properties->readLine()) !== null) {
            [$key, $value] = self::splitLine($line);
            $properties->put($key, $value);
        }

        return $properties->entries();
    }

    /**
     * @return list<int>
     */
    private static function toUnits(string $text): array
    {
        if ($text === '') {
            return [];
        }
        $units = unpack('n*', mb_convert_encoding($text, 'UTF-16BE', 'UTF-8'));

        return $units === false ? [] : array_values(array_map('intval', $units));
    }

    /**
     * @param list<int> $units
     */
    private static function pack(array $units): string
    {
        return $units === [] ? '' : pack('n*', ...$units);
    }

    private static function fromBinary(string $binary): string
    {
        return $binary === '' ? '' : mb_convert_encoding($binary, 'UTF-8', 'UTF-16BE');
    }

    /**
     * Properties.LineReader#readLine：读出一个逻辑行（跳过注释与空行、合并续行、去掉行首空白）；没有更多行时为 null。
     *
     * @return list<int>|null
     */
    private function readLine(): ?array
    {
        $buf = [];
        $skipWhiteSpace = true;
        $appendedLineBegin = false;
        $precedingBackslash = false;
        $length = count($this->in);
        while (true) {
            if ($this->off >= $length) {
                if ($buf === []) {
                    return null;
                }
                if ($precedingBackslash) {
                    array_pop($buf);
                }

                return $buf;
            }
            $c = $this->in[$this->off++];
            if ($skipWhiteSpace) {
                if ($c === 0x20 || $c === 0x09 || $c === 0x0C) {
                    continue;
                }
                if (!$appendedLineBegin && ($c === 0x0D || $c === 0x0A)) {
                    continue;
                }
                $skipWhiteSpace = false;
                $appendedLineBegin = false;
            }
            if ($buf === [] && ($c === 0x23 || $c === 0x21)) {
                // 注释读到行尾；文本在注释里结束时返回 -1
                while (true) {
                    if ($this->off >= $length) {
                        return null;
                    }
                    $c = $this->in[$this->off++];
                    if ($c === 0x0D || $c === 0x0A) {
                        break;
                    }
                }
                $skipWhiteSpace = true;
                continue;
            }
            if ($c !== 0x0A && $c !== 0x0D) {
                $buf[] = $c;
                $precedingBackslash = $c === 0x5C && !$precedingBackslash;
                continue;
            }
            if ($buf === []) {
                $skipWhiteSpace = true;
                continue;
            }
            if ($this->off >= $length) {
                if ($precedingBackslash) {
                    array_pop($buf);
                }

                return $buf;
            }
            if (!$precedingBackslash) {
                return $buf;
            }
            // 续行：去掉行尾的反斜杠，跳过下一行的行首空白；\r\n 当作一个换行
            array_pop($buf);
            $skipWhiteSpace = true;
            $appendedLineBegin = true;
            $precedingBackslash = false;
            if ($c === 0x0D && $this->in[$this->off] === 0x0A) {
                $this->off++;
            }
        }
    }

    /**
     * Properties#load0：键在第一个未转义的 `=`、`:` 或空白处结束；值跳过分隔符两侧的空白（最多再吃一个 `=` 或 `:`）。
     *
     * @param list<int> $line
     * @return array{0: list<int>, 1: list<int>}
     */
    private static function splitLine(array $line): array
    {
        $limit = count($line);
        $keyLen = 0;
        $valueStart = $limit;
        $hasSep = false;
        $precedingBackslash = false;
        while ($keyLen < $limit) {
            $c = $line[$keyLen];
            if (($c === 0x3D || $c === 0x3A) && !$precedingBackslash) {
                $valueStart = $keyLen + 1;
                $hasSep = true;
                break;
            }
            if (($c === 0x20 || $c === 0x09 || $c === 0x0C) && !$precedingBackslash) {
                $valueStart = $keyLen + 1;
                break;
            }
            $precedingBackslash = $c === 0x5C && !$precedingBackslash;
            $keyLen++;
        }
        while ($valueStart < $limit) {
            $c = $line[$valueStart];
            if ($c !== 0x20 && $c !== 0x09 && $c !== 0x0C) {
                if (!$hasSep && ($c === 0x3D || $c === 0x3A)) {
                    $hasSep = true;
                } else {
                    break;
                }
            }
            $valueStart++;
        }

        return [self::loadConvert($line, 0, $keyLen), self::loadConvert($line, $valueStart, $limit - $valueStart)];
    }

    /**
     * Properties#loadConvert：处理 \uXXXX、\t、\r、\n、\f，其它 `\x` 得到 x。
     *
     * @param list<int> $in
     * @return list<int>
     */
    private static function loadConvert(array $in, int $off, int $length): array
    {
        $end = $off + $length;
        $out = [];
        while ($off < $end) {
            $c = $in[$off++];
            if ($c !== 0x5C) {
                $out[] = $c;
                continue;
            }
            // 反斜杠不会是区间的最后一个字符（readLine 去掉了行尾的单个反斜杠，键在未转义的分隔符处结束）
            $c = $in[$off++];
            if ($c === 0x75) {
                if ($off > $end - 4) {
                    throw new \InvalidArgumentException('Malformed \uxxxx encoding.');
                }
                $value = 0;
                for ($i = 0; $i < 4; $i++) {
                    $c = $in[$off++];
                    $value = match (true) {
                        $c >= 0x30 && $c <= 0x39 => ($value << 4) + $c - 0x30,
                        $c >= 0x61 && $c <= 0x66 => ($value << 4) + 10 + $c - 0x61,
                        $c >= 0x41 && $c <= 0x46 => ($value << 4) + 10 + $c - 0x41,
                        default => throw new \InvalidArgumentException('Malformed \uxxxx encoding.'),
                    };
                }
                $out[] = $value;
                continue;
            }
            $out[] = match ($c) {
                0x74 => 0x09,
                0x72 => 0x0D,
                0x6E => 0x0A,
                0x66 => 0x0C,
                default => $c,
            };
        }

        return $out;
    }

    private static function tableSizeFor(int $c): int
    {
        $n = 1;
        while ($n < $c) {
            $n <<= 1;
        }

        return min($n, self::MAXIMUM_CAPACITY);
    }

    /**
     * String#hashCode 再按 ConcurrentHashMap#spread（只取 31 位）。
     *
     * @param list<int> $units
     */
    private static function spreadHash(array $units): int
    {
        $h = 0;
        foreach ($units as $c) {
            $h = (31 * $h + $c) & 0xFFFFFFFF;
        }

        return ($h ^ ($h >> 16)) & 0x7FFFFFFF;
    }

    /**
     * ConcurrentHashMap#putVal（onlyIfAbsent=false）。
     *
     * @param list<int> $keyUnits
     * @param list<int> $valueUnits
     */
    private function put(array $keyUnits, array $valueUnits): void
    {
        $hash = self::spreadHash($keyUnits);
        $key = self::pack($keyUnits);
        $value = self::pack($valueUnits);
        if ($this->bins === []) {
            $n = $this->sizeCtl > 0 ? $this->sizeCtl : self::DEFAULT_CAPACITY;
            $this->bins = array_fill(0, $n, null);
            $this->sizeCtl = $n - ($n >> 2);
        }
        $index = (count($this->bins) - 1) & $hash;
        $bin = $this->bins[$index];
        $binCount = 0;
        if ($bin === null) {
            $this->bins[$index] = ['tree' => false, 'nodes' => [[$hash, $key, $value]]];
        } elseif (!$bin['tree']) {
            // binCount 是遍历到的节点个数：命中第 j 个为 j+1，追加到长度 L 的链表末尾为 L
            $binCount = count($bin['nodes']);
            $replaced = false;
            foreach ($bin['nodes'] as $j => $node) {
                if ($node[0] === $hash && $node[1] === $key) {
                    $bin['nodes'][$j][2] = $value;
                    $binCount = $j + 1;
                    $replaced = true;
                    break;
                }
            }
            if (!$replaced) {
                $bin['nodes'][] = [$hash, $key, $value];
            }
            $this->bins[$index] = $bin;
            if ($binCount >= self::TREEIFY_THRESHOLD) {
                $this->treeifyBin($index);
            }
            if ($replaced) {
                return;
            }
        } else {
            // TreeBin#putTreeVal：已有的键原地替换；新节点放在 first 链的最前面
            $binCount = 2;
            foreach ($bin['nodes'] as $j => $node) {
                if ($node[0] === $hash && $node[1] === $key) {
                    $bin['nodes'][$j][2] = $value;
                    $this->bins[$index] = $bin;

                    return;
                }
            }
            array_unshift($bin['nodes'], [$hash, $key, $value]);
            $this->bins[$index] = $bin;
        }
        // addCount：计数加一后，元素数达到 sizeCtl 时扩容，直到低于阈值
        $this->count++;
        if ($binCount >= 0) {
            while ($this->count >= $this->sizeCtl && count($this->bins) < self::MAXIMUM_CAPACITY) {
                $this->transfer();
            }
        }
    }

    /**
     * 表长不足 64 时改为 tryPresize(n << 1)，否则把链表换成 TreeBin（顺序不变）。
     */
    private function treeifyBin(int $index): void
    {
        $n = count($this->bins);
        if ($n < self::MIN_TREEIFY_CAPACITY) {
            // tryPresize(n << 1)：表长不足 64，size 远小于 MAXIMUM_CAPACITY >>> 1，c 取 tableSizeFor(size + size/2 + 1)
            $size = $n << 1;
            $c = self::tableSizeFor($size + ($size >> 1) + 1);
            while ($c > $this->sizeCtl && count($this->bins) < self::MAXIMUM_CAPACITY) {
                $this->transfer();
            }

            return;
        }
        $bin = $this->bins[$index];
        if ($bin !== null && !$bin['tree']) {
            $bin['tree'] = true;
            $this->bins[$index] = $bin;
        }
    }

    /**
     * 扩容到两倍：链表按 lastRun 拆分（lastRun 起的尾段保持原序，之前的节点逐个头插，顺序反转）；TreeBin 按原序拆成
     * 高低两段，不超过 6 个节点时退回链表。
     */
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
                $next[$i] = self::newBin($lo, count($lo) > self::UNTREEIFY_THRESHOLD);
                $next[$i + $n] = self::newBin($hi, count($hi) > self::UNTREEIFY_THRESHOLD);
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
            $next[$i] = self::newBin($lo, false);
            $next[$i + $n] = self::newBin($hi, false);
        }
        $this->bins = $next;
        $this->sizeCtl = ($n << 1) - ($n >> 1);
    }

    /**
     * @param list<array{0: int, 1: string, 2: string}> $nodes
     * @return array{tree: bool, nodes: list<array{0: int, 1: string, 2: string}>}|null
     */
    private static function newBin(array $nodes, bool $tree): ?array
    {
        return $nodes === [] ? null : ['tree' => $tree, 'nodes' => $nodes];
    }

    /**
     * 按 Traverser 的顺序：桶下标从小到大，桶内按 next 链（TreeBin 按 first 链）。
     *
     * @return list<array{0: string, 1: string}>
     */
    private function entries(): array
    {
        $result = [];
        foreach ($this->bins as $bin) {
            foreach ($bin['nodes'] ?? [] as $node) {
                $result[] = [self::fromBinary($node[1]), self::fromBinary($node[2])];
            }
        }

        return $result;
    }
}
