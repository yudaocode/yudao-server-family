<?php

declare(strict_types=1);

namespace app\framework\web\binding;

/**
 * Spring 6.2 把请求参数文本转成整数与布尔的规则（StringToNumberConverterFactory + NumberUtils.parseNumber、
 * StringToBooleanConverter），与 Go `web` 包已实跑的实现一致。
 */
final class SpringNumbers
{
    /**
     * StringUtils.trimAllWhitespace：去掉全部 Character.isWhitespace 的字符（Unicode 空格、行、段分隔符与
     * U+0009–U+000D、U+001C–U+001F，不含不换行空格 U+00A0、U+2007、U+202F）。
     */
    public static function trimAllWhitespace(string $value): string
    {
        $trimmed = preg_replace('/[\t\n\x{0B}\f\r\x{1C}-\x{1F}\p{Zl}\p{Zp}]|(?![\x{A0}\x{2007}\x{202F}])\p{Zs}/u', '', $value);

        // 不是合法 UTF-8 时只去 ASCII 空白（结果照样转换失败，报错文案保留原值）
        return $trimmed ?? (string) preg_replace('/[\t\n\x0B\f\r\x1C-\x1F ]/', '', $value);
    }

    /**
     * Spring StringUtils.hasText：含有任一不是 Character.isWhitespace 的字符。
     */
    public static function hasText(?string $value): bool
    {
        return $value !== null && $value !== '' && self::trimAllWhitespace($value) !== '';
    }

    /**
     * 整数解析：`0x`、`0X`、`#` 前缀（可带 `-`）按十六进制（Long.decode），其余按 Long.parseLong / Integer.parseInt
     * （可带 `+`、`-`，只认 ASCII 数字）。失败或越界时返回 null。
     */
    public static function parseInteger(string $text, int $bits): ?int
    {
        [$min, $max] = $bits === 32 ? [-2147483648, 2147483647] : [PHP_INT_MIN, PHP_INT_MAX];
        $negative = str_starts_with($text, '-');
        $body = $negative ? substr($text, 1) : $text;
        foreach (['0x', '0X', '#'] as $prefix) {
            if (str_starts_with($body, $prefix)) {
                $digits = substr($body, strlen($prefix));
                if ($digits === '' || preg_match('/^[0-9a-fA-F]+\z/', $digits) !== 1) {
                    return null;
                }

                return self::fromDigits($negative, ltrim(strtolower($digits), '0'), 16, $min, $max);
            }
        }
        if (preg_match('/^([+-]?)([0-9]+)\z/', $text, $matches) !== 1) {
            return null;
        }

        return self::fromDigits($matches[1] === '-', ltrim($matches[2], '0'), 10, $min, $max);
    }

    /**
     * Integer.parseInt / Long.parseLong 按 char 逐个 Character.digit：可带一个 `+`、`-`，数字收 BMP 内任意 Unicode 十进制
     * 数字（全角、阿拉伯-印度数字等），补充平面的数字是代理对，不认。返回改写成 ASCII 的正负号加数字，不合法返回 null。
     */
    public static function javaDigits(string $text): ?string
    {
        if (preg_match('/^([+-]?)(\p{Nd}+)\z/u', $text, $matches) !== 1) {
            return null;
        }
        $digits = '';
        foreach (mb_str_split($matches[2]) as $char) {
            $code = mb_ord($char);
            if ($code > 0xFFFF) {
                return null;
            }
            // Unicode 的十进制数字按 0–9 连续成段，每段从 0 开始
            $start = $code;
            while ($start > 0 && preg_match('/^\p{Nd}\z/u', mb_chr($start - 1)) === 1) {
                $start--;
            }
            $digits .= (string) (($code - $start) % 10);
        }

        return $matches[1] . $digits;
    }

    /**
     * NumberUtils.parseNumber 失败时 NumberFormatException 的消息：十六进制数字以正负号开头为「Sign character in wrong
     * position」，其余为「For input string: "去掉前缀的值" under radix 16」（负数带 `-`）；十进制为「For input string: "值"」。
     */
    public static function numberError(string $text): string
    {
        $negative = str_starts_with($text, '-');
        $body = $negative ? substr($text, 1) : $text;
        foreach (['0x', '0X', '#'] as $prefix) {
            if (str_starts_with($body, $prefix)) {
                $digits = substr($body, strlen($prefix));
                if (str_starts_with($digits, '-') || str_starts_with($digits, '+')) {
                    return 'Sign character in wrong position';
                }

                return 'For input string: "' . ($negative ? '-' : '') . $digits . '" under radix 16';
            }
        }

        return 'For input string: "' . $text . '"';
    }

    /**
     * StringToBooleanConverter：去首尾空白后为空得到 null；true/on/yes/1 与 false/off/no/0（不区分大小写）；其它值抛出。
     */
    public static function parseBool(string $raw): ?bool
    {
        return match (strtolower(trim($raw))) {
            '' => null,
            'true', 'on', 'yes', '1' => true,
            'false', 'off', 'no', '0' => false,
            default => throw new \InvalidArgumentException('不是布尔值'),
        };
    }

    private static function fromDigits(bool $negative, string $digits, int $base, int $min, int $max): ?int
    {
        if ($digits === '') {
            return 0;
        }
        if ($base === 16) {
            if (strlen($digits) > 16) {
                return null;
            }
            $decimal = '0';
            foreach (str_split($digits) as $char) {
                $decimal = self::multiplyAdd($decimal, 16, (int) hexdec($char));
            }
            $digits = $decimal;
        }
        if (strlen($digits) > 19) {
            return null;
        }
        $number = filter_var(($negative ? '-' : '') . $digits, FILTER_VALIDATE_INT, ['options' => ['min_range' => $min, 'max_range' => $max]]);

        return $number === false ? null : $number;
    }

    /**
     * 十进制数字串乘以 factor 再加 addend（十六进制转十进制，避免 64 位溢出）。
     */
    private static function multiplyAdd(string $decimal, int $factor, int $addend): string
    {
        $result = '';
        $carry = $addend;
        for ($i = strlen($decimal) - 1; $i >= 0; $i--) {
            $value = ((int) $decimal[$i]) * $factor + $carry;
            $result = ($value % 10) . $result;
            $carry = intdiv($value, 10);
        }
        while ($carry > 0) {
            $result = ($carry % 10) . $result;
            $carry = intdiv($carry, 10);
        }

        return ltrim($result, '0') === '' ? '0' : ltrim($result, '0');
    }
}
