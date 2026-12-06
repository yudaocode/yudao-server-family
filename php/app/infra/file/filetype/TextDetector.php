<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * Tika 的 TextDetector 与 TextStatistics：统计各字节出现次数，判断像不像 ASCII 或 UTF-8 文本。
 */
final class TextDetector
{
    /**
     * TextDetector.detect：没有任何 magic 命中时的兜底，只看开头 $bytesToTest 个字节，
     * 像文本返回 true（text/plain），否则 false（application/octet-stream）。
     */
    public static function detectText(string $data, int $bytesToTest): bool
    {
        if (strlen($data) > $bytesToTest) {
            $data = substr($data, 0, $bytesToTest);
        }
        $counts = array_fill(0, 256, 0);
        foreach (count_chars($data, 1) as $byte => $n) {
            $counts[$byte] = $n;
        }
        $total = strlen($data);

        return self::isMostlyAscii($counts, $total) || self::looksLikeUtf8($counts);
    }

    /**
     * @param array<int, int> $counts
     */
    private static function count(array $counts, int $from, int $to): int
    {
        $n = 0;
        for ($i = $from; $i < $to; $i++) {
            $n += $counts[$i];
        }

        return $n;
    }

    /**
     * 允许出现在文本里的控制字符：制表、换行、回车、换页、ESC。
     *
     * @param array<int, int> $counts
     */
    private static function countSafeControl(array $counts): int
    {
        return $counts[0x09] + $counts[0x0A] + $counts[0x0D] + $counts[0x0C] + $counts[0x1B];
    }

    /**
     * isMostlyAscii：不安全的控制字符少于 2%，可打印 ASCII 加安全控制字符超过 90%。
     *
     * @param array<int, int> $counts
     */
    private static function isMostlyAscii(array $counts, int $total): bool
    {
        $control = self::count($counts, 0, 0x20);
        $ascii = self::count($counts, 0x20, 128);
        $safe = self::countSafeControl($counts);

        return $total > 0 && ($control - $safe) * 100 < $total * 2 && ($ascii + $safe) * 100 > $total * 90;
    }

    /**
     * looksLikeUTF8：UTF-8 起始字节与续字节数量大致对应，且没有 0xF8 以上的字节。
     *
     * @param array<int, int> $counts
     */
    private static function looksLikeUtf8(array $counts): bool
    {
        $control = self::count($counts, 0, 0x20);
        $utf8 = self::count($counts, 0x20, 0x80);
        $safe = self::countSafeControl($counts);
        $expectedContinuation = 0;
        $leading = [self::count($counts, 0xC0, 0xE0), self::count($counts, 0xE0, 0xF0), self::count($counts, 0xF0, 0xF8)];
        foreach ($leading as $i => $l) {
            $utf8 += $l;
            $expectedContinuation += ($i + 1) * $l;
        }
        $continuation = self::count($counts, 0x80, 0xC0);

        return $utf8 > 0 && $continuation <= $expectedContinuation && $continuation >= $expectedContinuation - 3
            && self::count($counts, 0xF8, 0x100) === 0 && ($control - $safe) * 100 < $utf8 * 2;
    }
}
