<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * 字符串辅助：按 Go 的 UTF-8 规则解码（非法字节逐个变成 U+FFFD）、UTF-16 码元转换、Java String.compareTo、
 * Java Character 的若干判定。Java 侧的字符串是 UTF-16，Tika 的排序、长度、截取都以码元为单位，所以这里统一换算。
 */
final class JavaStrings
{
    private const string REPLACEMENT = "\xEF\xBF\xBD";

    /** @var array<int, bool> */
    private static array $spaceCharCache = [];

    /** @var array<int, bool> */
    private static array $digitCache = [];

    /**
     * 解码 $s 在 $i 处的一个字符，规则同 Go 的 utf8.DecodeRuneInString：非法或不完整的序列返回 U+FFFD 且宽度为 1。
     */
    public static function decodeRune(string $s, int $i, int &$size): int
    {
        $n = strlen($s);
        $b0 = ord($s[$i]);
        if ($b0 < 0x80) {
            $size = 1;

            return $b0;
        }
        if ($b0 >= 0xC2 && $b0 <= 0xDF) {
            if ($i + 1 < $n) {
                $b1 = ord($s[$i + 1]);
                if (($b1 & 0xC0) === 0x80) {
                    $size = 2;

                    return (($b0 & 0x1F) << 6) | ($b1 & 0x3F);
                }
            }
        } elseif ($b0 >= 0xE0 && $b0 <= 0xEF) {
            if ($i + 2 < $n) {
                $b1 = ord($s[$i + 1]);
                $b2 = ord($s[$i + 2]);
                $lo = $b0 === 0xE0 ? 0xA0 : 0x80;
                $hi = $b0 === 0xED ? 0x9F : 0xBF;
                if ($b1 >= $lo && $b1 <= $hi && ($b2 & 0xC0) === 0x80) {
                    $size = 3;

                    return (($b0 & 0x0F) << 12) | (($b1 & 0x3F) << 6) | ($b2 & 0x3F);
                }
            }
        } elseif ($b0 >= 0xF0 && $b0 <= 0xF4) {
            if ($i + 3 < $n) {
                $b1 = ord($s[$i + 1]);
                $b2 = ord($s[$i + 2]);
                $b3 = ord($s[$i + 3]);
                $lo = $b0 === 0xF0 ? 0x90 : 0x80;
                $hi = $b0 === 0xF4 ? 0x8F : 0xBF;
                if ($b1 >= $lo && $b1 <= $hi && ($b2 & 0xC0) === 0x80 && ($b3 & 0xC0) === 0x80) {
                    $size = 4;

                    return (($b0 & 0x07) << 18) | (($b1 & 0x3F) << 12) | (($b2 & 0x3F) << 6) | ($b3 & 0x3F);
                }
            }
        }
        $size = 1;

        return 0xFFFD;
    }

    /**
     * 对应 Go 的 `[]rune(s)`：非法字节逐个变成 U+FFFD。
     *
     * @return list<int>
     */
    public static function codePoints(string $s): array
    {
        if ($s === '') {
            return [];
        }
        if (mb_check_encoding($s, 'UTF-8')) {
            $units = unpack('N*', mb_convert_encoding($s, 'UTF-32BE', 'UTF-8'));

            return $units === false ? [] : array_values($units);
        }
        $out = [];
        $n = strlen($s);
        for ($i = 0; $i < $n;) {
            $size = 1;
            $out[] = self::decodeRune($s, $i, $size);
            $i += $size;
        }

        return $out;
    }

    /**
     * 对应 Go 的 `string([]rune(s))`：把可能含非法 UTF-8 的字符串规整成合法 UTF-8，每个非法字节变成 U+FFFD。
     */
    public static function scrub(string $s): string
    {
        if ($s === '' || mb_check_encoding($s, 'UTF-8')) {
            return $s;
        }
        $out = '';
        $n = strlen($s);
        for ($i = 0; $i < $n;) {
            $size = 1;
            $r = self::decodeRune($s, $i, $size);
            $out .= $r === 0xFFFD && $size === 1 ? self::REPLACEMENT : substr($s, $i, $size);
            $i += $size;
        }

        return $out;
    }

    /**
     * 对应 Go 的 `string(rune)`：代理项与越界值得到 U+FFFD。
     */
    public static function chr(int $codePoint): string
    {
        if ($codePoint >= 0 && $codePoint < 0x80) {
            return chr($codePoint);
        }
        $s = mb_chr($codePoint, 'UTF-8');

        return $s === false ? self::REPLACEMENT : $s;
    }

    /**
     * @param list<int> $codePoints
     */
    public static function fromCodePoints(array $codePoints): string
    {
        $out = '';
        foreach ($codePoints as $cp) {
            $out .= self::chr($cp);
        }

        return $out;
    }

    /**
     * 对应 Go 的 `utf16.Encode([]rune(s))`。
     *
     * @return list<int>
     */
    public static function utf16Units(string $s): array
    {
        $units = [];
        foreach (self::codePoints($s) as $cp) {
            if ($cp >= 0x10000) {
                $cp -= 0x10000;
                $units[] = 0xD800 + ($cp >> 10);
                $units[] = 0xDC00 + ($cp & 0x3FF);
            } else {
                $units[] = $cp;
            }
        }

        return $units;
    }

    /**
     * 对应 Go 的 `string(utf16.Decode(units))`：成对的代理项合成增补平面字符，孤立的代理项变成 U+FFFD。
     *
     * @param list<int> $units
     */
    public static function fromUtf16Units(array $units): string
    {
        $out = '';
        $n = count($units);
        for ($i = 0; $i < $n; $i++) {
            $c = $units[$i];
            if ($c >= 0xD800 && $c < 0xDC00 && $i + 1 < $n && $units[$i + 1] >= 0xDC00 && $units[$i + 1] < 0xE000) {
                $out .= self::chr((($c - 0xD800) << 10) + ($units[$i + 1] - 0xDC00) + 0x10000);
                $i++;
            } elseif ($c >= 0xD800 && $c < 0xE000) {
                $out .= self::REPLACEMENT;
            } else {
                $out .= self::chr($c);
            }
        }

        return $out;
    }

    public static function isAscii(string $s): bool
    {
        return preg_match('/[^\x00-\x7F]/', $s) !== 1;
    }

    /**
     * Java String.length：按 UTF-16 码元计的长度。
     */
    public static function javaLength(string $s): int
    {
        if (self::isAscii($s)) {
            return strlen($s);
        }
        $n = 0;
        foreach (self::codePoints($s) as $cp) {
            $n += $cp >= 0x10000 ? 2 : 1;
        }

        return $n;
    }

    /**
     * Java String.compareTo：按 UTF-16 码元字典序比较，只保证符号（负、0、正）。
     */
    public static function compare(string $a, string $b): int
    {
        if (self::isAscii($a) && self::isAscii($b)) {
            return strcmp($a, $b);
        }
        // UTF-16BE 的字节序与码元数值序一致，较短的前缀更小
        return strcmp(
            mb_convert_encoding(self::scrub($a), 'UTF-16BE', 'UTF-8'),
            mb_convert_encoding(self::scrub($b), 'UTF-16BE', 'UTF-8'),
        );
    }

    /**
     * Go 的 strings.ToLower：逐字符的简单小写映射（不展开 U+0130 等特殊情形）。
     */
    public static function toLower(string $s): string
    {
        if (self::isAscii($s)) {
            return strtolower($s);
        }

        return mb_convert_case(self::scrub($s), MB_CASE_LOWER_SIMPLE, 'UTF-8');
    }

    /**
     * Go 的 strings.TrimSpace：去掉首尾的 Unicode 空白。
     */
    public static function trimSpace(string $s): string
    {
        $class = '[\t\n\x0B\f\r \x{85}\x{A0}\x{1680}\x{2000}-\x{200A}\x{2028}\x{2029}\x{202F}\x{205F}\x{3000}]';
        $r = preg_replace('/\A' . $class . '+|' . $class . '+\z/u', '', self::scrub($s));

        return $r ?? $s;
    }

    /**
     * Java Character.isSpaceChar：Zs、Zl、Zp 三个类别（$unit 是 UTF-16 码元，代理项不属于任何一类）。
     */
    public static function isSpaceChar(int $unit): bool
    {
        if ($unit < 0x80) {
            return $unit === 0x20;
        }
        if (isset(self::$spaceCharCache[$unit])) {
            return self::$spaceCharCache[$unit];
        }
        $ch = $unit >= 0xD800 && $unit < 0xE000 ? false : mb_chr($unit, 'UTF-8');
        $r = $ch !== false && preg_match('/\A[\p{Zs}\p{Zl}\p{Zp}]\z/u', $ch) === 1;
        self::$spaceCharCache[$unit] = $r;

        return $r;
    }

    /**
     * Java Character.isDigit / Go unicode.IsDigit：Nd 类别。
     */
    public static function isDigit(int $unit): bool
    {
        if ($unit < 0x80) {
            return $unit >= 0x30 && $unit <= 0x39;
        }
        if (isset(self::$digitCache[$unit])) {
            return self::$digitCache[$unit];
        }
        $ch = $unit >= 0xD800 && $unit < 0xE000 ? false : mb_chr($unit, 'UTF-8');
        $r = $ch !== false && preg_match('/\A\p{Nd}\z/u', $ch) === 1;
        self::$digitCache[$unit] = $r;

        return $r;
    }

    /**
     * Go 的 strconv.ParseInt（不含下划线与前缀）：非法或超出 $bits 位有符号范围返回 null。
     */
    public static function parseInt(string $s, int $base, int $bits): ?int
    {
        if (preg_match('/\A[+-]?[0-9A-Za-z]+\z/', $s) !== 1) {
            return null;
        }
        $negative = $s[0] === '-';
        $digits = ltrim($s, '+-');
        $value = 0;
        $limit = $bits >= 64 ? PHP_INT_MAX : (1 << ($bits - 1)) - 1;
        for ($i = 0, $n = strlen($digits); $i < $n; $i++) {
            $ch = ord($digits[$i]);
            if ($ch >= 0x30 && $ch <= 0x39) {
                $d = $ch - 0x30;
            } elseif ($ch >= 0x61 && $ch <= 0x7A) {
                $d = $ch - 0x61 + 10;
            } else {
                $d = $ch - 0x41 + 10;
            }
            if ($d >= $base) {
                return null;
            }
            if ($value > intdiv(PHP_INT_MAX - $d, $base)) {
                return null;
            }
            $value = $value * $base + $d;
        }
        if ($negative) {
            return $value > $limit + 1 ? null : -$value;
        }

        return $value > $limit ? null : $value;
    }

    /**
     * hutool StrUtil.isBlank（5.8.x）：空串或全部是空白字符。空白字符按 CharUtil.isBlankChar：Character.isWhitespace、
     * Character.isSpaceChar，以及 U+FEFF、U+202A、U+0000、U+3164、U+2800、U+200C、U+180E。
     * Character.isWhitespace 是空格分隔符（不含不间断空格 U+00A0、U+2007、U+202F）、行与段分隔符，
     * 以及 \t \n \u000B \f \r 和 \u001C-\u001F；它与 isSpaceChar 的并集等于 Zs、Zl、Zp 加上这些控制字符。
     */
    public static function isBlank(string $s): bool
    {
        return preg_match(
            '/\A[\p{Zs}\p{Zl}\p{Zp}\t\n\x0B\f\r\x1C-\x1F\x{FEFF}\x{202A}\x{0}\x{3164}\x{2800}\x{200C}\x{180E}]*\z/u',
            self::scrub($s),
        ) === 1;
    }
}
