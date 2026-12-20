<?php

declare(strict_types=1);

namespace app\framework\apilog;

/**
 * API 日志用到的 Java 文本规则：按 UTF-16 码元计数与截断、String#hashCode、Jackson 的字符串转义、Double#toString。
 */
final class StringUtils
{
    private const string UPPER_HEX = '0123456789ABCDEF';

    /**
     * 按 Java 解码 UTF-8 的结果整理文本：非法字节逐个换成 U+FFFD（InputStreamReader 的替换字符）。
     */
    public static function scrub(string $text): string
    {
        if (mb_check_encoding($text, 'UTF-8')) {
            return $text;
        }
        $previous = mb_substitute_character();
        mb_substitute_character(0xFFFD);
        try {
            return mb_scrub($text, 'UTF-8');
        } finally {
            mb_substitute_character($previous);
        }
    }

    /**
     * UTF-16 码元（文本须是合法 UTF-8）。
     *
     * @return list<int>
     */
    public static function utf16Units(string $text): array
    {
        if ($text === '') {
            return [];
        }
        $units = unpack('n*', mb_convert_encoding($text, 'UTF-16BE', 'UTF-8'));

        return $units === false ? [] : array_values($units);
    }

    /**
     * UTF-16 码元转文本；落单的代理项按 Java String#getBytes(UTF-8) 写成 `?`。
     *
     * @param list<int> $units
     */
    public static function fromUtf16(array $units): string
    {
        $result = '';
        $count = count($units);
        for ($i = 0; $i < $count; $i++) {
            $unit = $units[$i];
            if ($unit >= 0xD800 && $unit <= 0xDBFF && $i + 1 < $count && $units[$i + 1] >= 0xDC00 && $units[$i + 1] <= 0xDFFF) {
                $result .= mb_chr(0x10000 + (($unit - 0xD800) << 10) + ($units[$i + 1] - 0xDC00), 'UTF-8');
                $i++;
            } elseif ($unit >= 0xD800 && $unit <= 0xDFFF) {
                $result .= '?';
            } else {
                $result .= mb_chr($unit, 'UTF-8');
            }
        }

        return $result;
    }

    /**
     * yudao StrUtils#maxLength(str, max)（hutool StrUtil.maxLength(str, max - 3)）：超过 max - 3 个 UTF-16 码元时取前
     * max - 3 个再接 `...`。
     */
    public static function maxLength(string $text, int $max): string
    {
        $prefix = self::prefixUnits($text, $max - 3);

        return $prefix === null ? $text : $prefix . '...';
    }

    /**
     * hutool StrUtil#subPre：取前 n 个 UTF-16 码元。
     */
    public static function subPre(string $text, int $length): string
    {
        return self::prefixUnits($text, $length) ?? $text;
    }

    /**
     * 超过 limit 个 UTF-16 码元时返回前 limit 个码元的文本，否则 null（文本须是合法 UTF-8）。只转换开头一段：每个码元
     * 至多 3 个 UTF-8 字节，前 3 × (limit + 1) 字节已覆盖前 limit + 1 个码元，长文本不整段展开。
     */
    private static function prefixUnits(string $text, int $limit): ?string
    {
        if (strlen($text) <= $limit) {
            return null;
        }
        $head = mb_strcut($text, 0, 3 * ($limit + 1), 'UTF-8');
        $units = self::utf16Units($head);
        if (count($units) <= $limit && strlen($head) === strlen($text)) {
            return null;
        }

        return self::fromUtf16(array_slice($units, 0, $limit));
    }

    /**
     * Java String#hashCode（无符号 32 位）：按 UTF-16 码元 h = 31 * h + c。
     */
    public static function hashCode(string $text): int
    {
        $hash = 0;
        $utf16 = $text === '' ? '' : mb_convert_encoding($text, 'UTF-16BE', 'UTF-8');
        $length = strlen($utf16);
        for ($i = 0; $i + 1 < $length; $i += 2) {
            $hash = (31 * $hash + (ord($utf16[$i]) << 8 | ord($utf16[$i + 1]))) & 0xFFFFFFFF;
        }

        return $hash;
    }

    /**
     * Jackson 输出的 JSON 字符串字面量（含引号）：只转义 `"`、`\` 与小于 0x20 的控制字符（\b \t \n \f \r，其余
     * \u00XX 大写十六进制），其它字符原样。
     */
    public static function quote(string $text): string
    {
        $escaped = preg_replace_callback('/["\\\\\x00-\x1F]/', static function (array $match): string {
            $char = $match[0];

            return match ($char) {
                '"' => '\\"',
                '\\' => '\\\\',
                "\x08" => '\\b',
                "\t" => '\\t',
                "\n" => '\\n',
                "\x0C" => '\\f',
                "\r" => '\\r',
                default => '\\u00' . self::UPPER_HEX[ord($char) >> 4] . self::UPPER_HEX[ord($char) & 0xF],
            };
        }, $text);

        return '"' . ($escaped ?? $text) . '"';
    }

    /**
     * Java Double#toString：10^-3 <= |d| < 10^7 用定点小数（至少一位小数），否则 `d.dddE±n`；数字取能还原该 double 的
     * 最短十进制（至少两位有效数字能还原时取两位，如 4.9E-324）。
     */
    public static function doubleString(float $value): string
    {
        if (is_nan($value)) {
            return 'NaN';
        }
        if (is_infinite($value)) {
            return $value > 0 ? 'Infinity' : '-Infinity';
        }
        if ($value === 0.0) {
            return fdiv(1.0, $value) < 0 ? '-0.0' : '0.0';
        }
        $sign = $value < 0 ? '-' : '';
        $value = abs($value);
        $formatted = sprintf('%.16e', $value);
        for ($precision = 0; $precision <= 16; $precision++) {
            $candidate = sprintf('%.' . $precision . 'e', $value);
            if ((float) $candidate === $value) {
                $formatted = $candidate;
                if ($precision === 0) {
                    $two = sprintf('%.1e', $value);
                    if ((float) $two === $value) {
                        $formatted = $two;
                    }
                }
                break;
            }
        }
        [$mantissa, $exponentText] = explode('e', $formatted, 2);
        $mantissa = rtrim(rtrim($mantissa, '0'), '.');
        if ($mantissa === '') {
            $mantissa = '0';
        }
        $digits = str_replace('.', '', $mantissa);
        $exponent = (int) $exponentText;
        if ($value >= 1e-3 && $value < 1e7) {
            $point = $exponent + 1;
            if ($point <= 0) {
                [$integer, $fraction] = ['0', str_repeat('0', -$point) . $digits];
            } elseif ($point >= strlen($digits)) {
                [$integer, $fraction] = [$digits . str_repeat('0', $point - strlen($digits)), '0'];
            } else {
                [$integer, $fraction] = [substr($digits, 0, $point), substr($digits, $point)];
            }

            return $sign . $integer . '.' . $fraction;
        }
        $fraction = substr($digits, 1);

        return $sign . $digits[0] . '.' . ($fraction === '' ? '0' : $fraction) . 'E' . $exponent;
    }
}
