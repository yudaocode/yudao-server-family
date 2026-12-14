<?php

declare(strict_types=1);

namespace app\framework\job\quartz;

/**
 * Quartz 解析用到的 Java String 操作：字符串表示为 UTF-16 码元列表（list<int>），按 char 下标取值、截取，
 * 越界时同 Java 抛 StringIndexOutOfBoundsException（以 JavaRuntimeError 表示）。
 *
 * 照 Go 版 go/internal/framework/job/javastring.go 移植。
 *
 * @internal 只供本目录使用
 */
final class JavaString
{
    /**
     * String#toUpperCase(Locale.US)：逐码点映射（表见 JavaChars），其余码点不变。UTF-8 的解码规则同 Go：
     * 不合法的字节逐个按 U+FFFD。
     *
     * @return list<int>
     */
    public static function upperUS(string $s): array
    {
        $out = [];
        $n = strlen($s);
        for ($i = 0; $i < $n;) {
            [$cp, $size] = self::decodeRune($s, $i, $n);
            $i += $size;
            $mapped = JavaChars::UPPER[$cp] ?? null;
            if ($mapped !== null) {
                array_push($out, ...$mapped);
            } elseif ($cp > 0xFFFF) {
                $cp -= 0x10000;
                $out[] = 0xD800 + ($cp >> 10);
                $out[] = 0xDC00 + ($cp & 0x3FF);
            } else {
                $out[] = $cp;
            }
        }

        return $out;
    }

    /**
     * Go utf8.DecodeRuneInString：返回码点与字节数，不合法时为 [0xFFFD, 1]。
     *
     * @return array{int, int}
     */
    private static function decodeRune(string $s, int $i, int $n): array
    {
        $b0 = ord($s[$i]);
        if ($b0 < 0x80) {
            return [$b0, 1];
        }
        if ($b0 < 0xC2 || $b0 > 0xF4) {
            return [0xFFFD, 1];
        }
        $size = $b0 < 0xE0 ? 2 : ($b0 < 0xF0 ? 3 : 4);
        if ($i + $size > $n) {
            // 截断的序列：Go 同样只消耗首字节（之后的续字节各自按 U+FFFD）
            $size = $n - $i;
        }
        [$lo, $hi] = match ($b0) {
            0xE0 => [0xA0, 0xBF],
            0xED => [0x80, 0x9F],
            0xF0 => [0x90, 0xBF],
            0xF4 => [0x80, 0x8F],
            default => [0x80, 0xBF],
        };
        $need = $b0 < 0xE0 ? 2 : ($b0 < 0xF0 ? 3 : 4);
        if ($size < 2) {
            return [0xFFFD, 1];
        }
        $b1 = ord($s[$i + 1]);
        if ($b1 < $lo || $b1 > $hi) {
            return [0xFFFD, 1];
        }
        if ($need === 2) {
            return [(($b0 & 0x1F) << 6) | ($b1 & 0x3F), 2];
        }
        if ($size < 3) {
            return [0xFFFD, 1];
        }
        $b2 = ord($s[$i + 2]);
        if ($b2 < 0x80 || $b2 > 0xBF) {
            return [0xFFFD, 1];
        }
        if ($need === 3) {
            return [(($b0 & 0x0F) << 12) | (($b1 & 0x3F) << 6) | ($b2 & 0x3F), 3];
        }
        if ($size < 4) {
            return [0xFFFD, 1];
        }
        $b3 = ord($s[$i + 3]);
        if ($b3 < 0x80 || $b3 > 0xBF) {
            return [0xFFFD, 1];
        }

        return [(($b0 & 0x07) << 18) | (($b1 & 0x3F) << 12) | (($b2 & 0x3F) << 6) | ($b3 & 0x3F), 4];
    }

    /**
     * @param list<int> $s
     *
     * @throws JavaRuntimeError
     */
    public static function charAt(array $s, int $i): int
    {
        if ($i < 0 || $i >= count($s)) {
            throw new JavaRuntimeError('StringIndexOutOfBoundsException');
        }

        return $s[$i];
    }

    /**
     * @param list<int> $s
     *
     * @return list<int>
     *
     * @throws JavaRuntimeError
     */
    public static function substring(array $s, int $begin, int $end): array
    {
        if ($begin < 0 || $end > count($s) || $begin > $end) {
            throw new JavaRuntimeError('StringIndexOutOfBoundsException');
        }

        return array_slice($s, $begin, $end - $begin);
    }

    /**
     * 码元转回 UTF-8（只用于名称查表与错误说明；落单的代理码元按 U+FFFD）。
     *
     * @param list<int> $s
     */
    public static function toUtf8(array $s): string
    {
        $out = '';
        $n = count($s);
        for ($i = 0; $i < $n; $i++) {
            $u = $s[$i];
            if ($u >= 0xD800 && $u <= 0xDBFF && $i + 1 < $n && $s[$i + 1] >= 0xDC00 && $s[$i + 1] <= 0xDFFF) {
                $u = 0x10000 + (($u - 0xD800) << 10) + ($s[++$i] - 0xDC00);
            } elseif ($u >= 0xD800 && $u <= 0xDFFF) {
                $u = 0xFFFD;
            }
            $out .= mb_chr($u, 'UTF-8');
        }

        return $out;
    }

    /**
     * @param list<int> $s
     */
    public static function equalsAscii(array $s, string $ascii): bool
    {
        if (count($s) !== strlen($ascii)) {
            return false;
        }
        foreach ($s as $i => $u) {
            if ($u !== ord($ascii[$i])) {
                return false;
            }
        }

        return true;
    }

    /**
     * @param list<int> $s
     */
    public static function indexOf(array $s, int $c, int $from): int
    {
        $n = count($s);
        for ($i = max($from, 0); $i < $n; $i++) {
            if ($s[$i] === $c) {
                return $i;
            }
        }

        return -1;
    }

    /**
     * String#trim：去掉首尾不大于 U+0020 的码元。
     *
     * @param list<int> $s
     *
     * @return list<int>
     */
    public static function trim(array $s): array
    {
        $begin = 0;
        $end = count($s);
        while ($begin < $end && $s[$begin] <= 0x20) {
            $begin++;
        }
        while ($end > $begin && $s[$end - 1] <= 0x20) {
            $end--;
        }

        return array_slice($s, $begin, $end - $begin);
    }

    /**
     * StringTokenizer(s, delims)：按分隔码元切分，跳过空串。
     *
     * @param list<int> $s
     *
     * @return list<list<int>>
     */
    public static function tokens(array $s, string $delims): array
    {
        $isDelim = [];
        foreach (str_split($delims) as $d) {
            $isDelim[ord($d)] = true;
        }
        $out = [];
        $n = count($s);
        for ($i = 0; $i < $n;) {
            while ($i < $n && isset($isDelim[$s[$i]])) {
                $i++;
            }
            $start = $i;
            while ($i < $n && !isset($isDelim[$s[$i]])) {
                $i++;
            }
            if ($i > $start) {
                $out[] = array_slice($s, $start, $i - $start);
            }
        }

        return $out;
    }

    /**
     * s.matches("^L-[0-9]*[W]?")。
     *
     * @param list<int> $s
     */
    public static function isLastDayToken(array $s): bool
    {
        $n = count($s);
        if ($n < 2 || $s[0] !== 0x4C || $s[1] !== 0x2D) {
            return false;
        }
        $i = 2;
        while ($i < $n && $s[$i] >= 0x30 && $s[$i] <= 0x39) {
            $i++;
        }
        if ($i < $n && $s[$i] === 0x57) {
            $i++;
        }

        return $i === $n;
    }

    /**
     * Integer#parseInt(s)：可带一个正负号，数字按 Character#digit(char, 10)（含非 ASCII 的十进制数字），
     * 超出 int 范围或格式不对时抛 NumberFormatException。
     *
     * @param list<int> $s
     *
     * @throws JavaRuntimeError
     */
    public static function parseInt(array $s): int
    {
        $n = count($s);
        if ($n === 0) {
            throw new JavaRuntimeError('NumberFormatException');
        }
        $negative = false;
        $i = 0;
        $limit = -2147483647;
        $first = $s[0];
        if ($first < 0x30) {
            if ($first === 0x2D) {
                $negative = true;
                $limit = -2147483648;
            } elseif ($first !== 0x2B) {
                throw new JavaRuntimeError('NumberFormatException');
            }
            if ($n === 1) {
                throw new JavaRuntimeError('NumberFormatException');
            }
            $i++;
        }
        $multmin = intdiv($limit, 10);
        $result = 0;
        while ($i < $n) {
            $digit = JavaChars::DIGITS[$s[$i]] ?? null;
            $i++;
            if ($digit === null || $result < $multmin) {
                throw new JavaRuntimeError('NumberFormatException');
            }
            $result *= 10;
            if ($result < $limit + $digit) {
                throw new JavaRuntimeError('NumberFormatException');
            }
            $result -= $digit;
        }

        return $negative ? $result : -$result;
    }
}
