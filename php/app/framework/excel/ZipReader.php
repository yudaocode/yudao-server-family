<?php

declare(strict_types=1);

namespace app\framework\excel;

/**
 * 最小的 ZIP 读取器：运行环境没有 ext-zip，按中央目录定位条目，用 inflate_add 流式解压（只支持存储与 DEFLATE，不支持
 * 加密与 ZIP64）。
 *
 * 逐条目解压检查（按实际字节数计量，声明的大小可以伪造）：解压总量不超过 maxUnzippedBytes；单个条目解压超过 100 KB 后压缩比
 * 不超过 100 倍（POI ZipSecureFile 的最小压缩比 0.01）；CRC 必须与中央目录一致。
 */
final class ZipReader
{
    /** 导入文件解压后的总字节上限（Java 没有总量上限，与 Rust、Go 一致）。 */
    public const int MAX_UNZIPPED_BYTES = 256 << 20;
    /** POI ZipSecureFile：条目解压超过这个字节数后才检查压缩比。 */
    private const int GRACE_ENTRY_BYTES = 100 << 10;
    /** POI ZipSecureFile.MIN_INFLATE_RATIO = 0.01。 */
    private const int MAX_INFLATE_RATIO = 100;
    private const int CHUNK = 8192;

    /**
     * 解压全部条目做检查，返回 keep 返回 true 的条目内容（条目名 → 内容）。
     *
     * @param \Closure(string): bool $keep
     * @return array<string, string>
     */
    public static function extract(string $content, \Closure $keep, int $maxUnzippedBytes = self::MAX_UNZIPPED_BYTES): array
    {
        $entries = [];
        $total = 0;
        foreach (self::centralDirectory($content) as $entry) {
            if (str_ends_with($entry['name'], '/')) {
                continue;
            }
            $collect = $keep($entry['name']);
            $data = self::inflateEntry($content, $entry, $collect, $maxUnzippedBytes - $total);
            $total += $data['read'];
            if ($collect) {
                $entries[$entry['name']] = $data['content'];
            }
        }

        return $entries;
    }

    /**
     * @return list<array{name: string, method: int, flags: int, crc: int, compressed: int, size: int, offset: int}>
     */
    private static function centralDirectory(string $content): array
    {
        $end = strrpos($content, "PK\x05\x06");
        if ($end === false || strlen($content) < $end + 22) {
            throw new ExcelException('Excel 文件不是合法的 xlsx: 找不到 ZIP 中央目录');
        }
        /** @var array{count: int, size: int, offset: int} $head */
        $head = unpack('x10/vcount/Vsize/Voffset', $content, $end);
        if ($head['count'] === 0xFFFF || $head['size'] === 0xFFFFFFFF || $head['offset'] === 0xFFFFFFFF) {
            throw new ExcelException('Excel 文件不是合法的 xlsx: 不支持 ZIP64');
        }
        $position = $head['offset'];
        $entries = [];
        for ($i = 0; $i < $head['count']; $i++) {
            if (substr($content, $position, 4) !== "PK\x01\x02" || strlen($content) < $position + 46) {
                throw new ExcelException('Excel 文件不是合法的 xlsx: ZIP 中央目录损坏');
            }
            /** @var array{flags: int, method: int, crc: int, compressed: int, size: int, nameLength: int, extraLength: int, commentLength: int, offset: int} $h */
            $h = unpack('x8/vflags/vmethod/x4/Vcrc/Vcompressed/Vsize/vnameLength/vextraLength/vcommentLength/x8/Voffset', $content, $position);
            $name = substr($content, $position + 46, $h['nameLength']);
            if (strlen($name) !== $h['nameLength']) {
                throw new ExcelException('Excel 文件不是合法的 xlsx: ZIP 中央目录损坏');
            }
            if (($h['flags'] & 1) !== 0) {
                throw new ExcelException('Excel 文件条目 ' . $name . ' 已加密');
            }
            $entries[] = [
                'name' => $name, 'method' => $h['method'], 'flags' => $h['flags'], 'crc' => $h['crc'],
                'compressed' => $h['compressed'], 'size' => $h['size'], 'offset' => $h['offset'],
            ];
            $position += 46 + $h['nameLength'] + $h['extraLength'] + $h['commentLength'];
        }

        return $entries;
    }

    /**
     * @param array{name: string, method: int, flags: int, crc: int, compressed: int, size: int, offset: int} $entry
     * @return array{read: int, content: string}
     */
    private static function inflateEntry(string $content, array $entry, bool $collect, int $budget): array
    {
        $name = $entry['name'];
        if (substr($content, $entry['offset'], 4) !== "PK\x03\x04" || strlen($content) < $entry['offset'] + 30) {
            throw new ExcelException('Excel 文件条目 ' . $name . ' 无法读取: 本地文件头损坏');
        }
        /** @var array{nameLength: int, extraLength: int} $local */
        $local = unpack('x26/vnameLength/vextraLength', $content, $entry['offset']);
        $raw = substr($content, $entry['offset'] + 30 + $local['nameLength'] + $local['extraLength'], $entry['compressed']);
        if (strlen($raw) !== $entry['compressed']) {
            throw new ExcelException('Excel 文件条目 ' . $name . ' 无法读取: 数据被截断');
        }

        $hash = hash_init('crc32b');
        $out = '';
        $read = 0;
        $check = static function (int $chunkLength) use (&$read, $budget, $entry, $name): void {
            $read += $chunkLength;
            if ($read > $budget) {
                throw new ExcelException(sprintf('Excel 文件解压后超过 %d 字节', self::MAX_UNZIPPED_BYTES));
            }
            if ($read > self::GRACE_ENTRY_BYTES && $read > $entry['compressed'] * self::MAX_INFLATE_RATIO) {
                throw new ExcelException(sprintf('Excel 文件条目 %s 的压缩比超过 %d 倍', $name, self::MAX_INFLATE_RATIO));
            }
        };
        if ($entry['method'] === 0) {
            $check(strlen($raw));
            hash_update($hash, $raw);
            $out = $collect ? $raw : '';
        } elseif ($entry['method'] === 8) {
            $context = inflate_init(ZLIB_ENCODING_RAW);
            if ($context === false) {
                throw new ExcelException('Excel 文件条目 ' . $name . ' 无法读取: 无法初始化解压');
            }
            $length = strlen($raw);
            for ($offset = 0; $offset < $length || $offset === 0; $offset += self::CHUNK) {
                $chunk = substr($raw, $offset, self::CHUNK);
                $last = $offset + self::CHUNK >= $length;
                $piece = self::inflateChunk($context, $chunk, $last, $name);
                $check(strlen($piece));
                hash_update($hash, $piece);
                if ($collect) {
                    $out .= $piece;
                }
                if ($last) {
                    break;
                }
            }
            if (inflate_get_status($context) !== ZLIB_STREAM_END) {
                throw new ExcelException('Excel 文件条目 ' . $name . ' 无法读取: 压缩数据不完整');
            }
        } else {
            throw new ExcelException('Excel 文件条目 ' . $name . ' 无法读取: 不支持的压缩方法 ' . $entry['method']);
        }
        if (hexdec(hash_final($hash)) !== $entry['crc']) {
            throw new ExcelException('Excel 文件条目 ' . $name . ' 无法读取: 校验和不一致');
        }

        return ['read' => $read, 'content' => $out];
    }

    private static function inflateChunk(\InflateContext $context, string $chunk, bool $last, string $name): string
    {
        $failure = null;
        set_error_handler(static function (int $severity, string $message) use (&$failure): bool {
            $failure = $message;

            return true;
        });
        try {
            $piece = inflate_add($context, $chunk, $last ? ZLIB_FINISH : ZLIB_NO_FLUSH);
        } finally {
            restore_error_handler();
        }
        if ($piece === false || $failure !== null) {
            throw new ExcelException('Excel 文件条目 ' . $name . ' 无法读取: ' . ($failure ?? '解压失败'));
        }

        return $piece;
    }
}
