<?php

declare(strict_types=1);

namespace app\framework\excel;

use app\framework\web\binding\SpringNumbers;

/**
 * Java 数值转换的语义：Long#valueOf、Integer#valueOf、BigDecimal#toPlainString 与 BigDecimal#longValue。
 */
final class JavaNumbers
{
    /**
     * Long#valueOf(String)：可选正负号加十进制数字，超出 64 位范围时失败（null）。
     */
    public static function parseLong(string $text): ?int
    {
        if (preg_match('/^([+-]?)([0-9]+)$/D', $text, $m) !== 1) {
            return null;
        }
        $digits = ltrim($m[2], '0');
        $canonical = $digits === '' ? '0' : $digits;
        $negative = $m[1] === '-' && $canonical !== '0';
        $value = (int) $canonical;
        // 超出范围时 PHP 把 (int) 饱和为 PHP_INT_MAX，往返比较即可识别；PHP_INT_MIN 单独处理
        if ($negative && $canonical === '9223372036854775808') {
            return PHP_INT_MIN;
        }
        if ((string) $value !== $canonical) {
            return null;
        }

        return $negative ? -$value : $value;
    }

    /**
     * Integer#valueOf(String)。
     */
    public static function parseInt(string $text): ?int
    {
        $value = self::parseLong($text);

        return $value !== null && $value >= -2147483648 && $value <= 2147483647 ? $value : null;
    }

    /**
     * 原文是否能按 BigDecimal 解析（`new BigDecimal(String)`：可选正负号、十进制数字、可选小数部分与指数）。
     */
    public static function isDecimal(string $raw): bool
    {
        return self::decompose($raw) !== null;
    }

    /**
     * BigDecimal#toPlainString（XLSX 的 `<v>` 原文按 BigDecimal 解析）：保留原文的小数位数，不用指数；原文不是合法的
     * 十进制数时原样返回。
     */
    public static function plainString(string $raw): string
    {
        $parts = self::decompose($raw);
        if ($parts === null) {
            return $raw;
        }
        [$negative, $digits, $scale] = $parts;
        // unscaledValue 没有前导 0；值为 0 时没有负号，负的 scale 也不补 0
        $digits = ltrim($digits, '0');
        $isZero = $digits === '';
        $sign = $negative && !$isZero ? '-' : '';
        if ($scale <= 0) {
            return $isZero ? '0' : $sign . $digits . str_repeat('0', -$scale);
        }
        $digits = str_pad($isZero ? '0' : $digits, $scale + 1, '0', STR_PAD_LEFT);

        return $sign . substr($digits, 0, -$scale) . '.' . substr($digits, -$scale);
    }

    /**
     * BigDecimal#longValue：舍去小数部分，超出 64 位范围时取低 64 位；原文不是合法的十进制数时为 null。
     */
    public static function longValue(string $raw): ?int
    {
        $parts = self::parseDecimal($raw);
        if ($parts === null) {
            return null;
        }
        [$negative, $digits, $scale] = $parts;
        if ($scale <= -64) {
            // 末尾有 64 个以上的 0，低 64 位全是 0
            return 0;
        }
        if ($scale > 0) {
            $digits = strlen($digits) > $scale ? substr($digits, 0, -$scale) : '';
        }
        // scale 为负时整数部分再补 -scale 个 0：低 64 位只取决于 digits × 10^-scale 对 2^64 取模，逐位累乘即可
        $low = 0;
        $high = 0;
        foreach (str_split($digits === '' ? '0' : $digits) as $ch) {
            [$high, $low] = self::mulAdd10($high, $low, (int) $ch);
        }
        for ($i = 0; $i < -$scale; $i++) {
            [$high, $low] = self::mulAdd10($high, $low, 0);
        }
        $value = ($high << 32) | $low;
        if ($negative) {
            // 补码取负；PHP_INT_MIN 取负仍为自身
            $value = $value === PHP_INT_MIN ? PHP_INT_MIN : -$value;
        }

        return $value;
    }

    /**
     * (high:low) × 10 + digit，模 2^64；high、low 各 32 位。
     *
     * @return array{0: int, 1: int}
     */
    private static function mulAdd10(int $high, int $low, int $digit): array
    {
        $low = $low * 10 + $digit;
        $carry = $low >> 32;
        $low &= 0xFFFFFFFF;
        $high = ($high * 10 + $carry) & 0xFFFFFFFF;

        return [$high, $low];
    }

    /**
     * 要展开成不带指数文本的数值（isDecimal、plainString）：scale 的绝对值超过 10 万时视为不合法，避免展开成超长文本。
     *
     * @return array{0: bool, 1: string, 2: int}|null
     */
    private static function decompose(string $raw): ?array
    {
        $parts = self::parseDecimal($raw);

        return $parts === null || abs($parts[2]) > 100_000 ? null : $parts;
    }

    /**
     * `new BigDecimal(String)`：拆成 [负号, 去掉小数点的全部数字, 小数位数 scale]，值 = ±数字 × 10^-scale（同 BigDecimal 的
     * unscaledValue 与 scale）。数字按 Character#isDigit，收 BMP 内各种文字的十进制数字；指数与 scale 超出 int 时不合法。
     *
     * @return array{0: bool, 1: string, 2: int}|null
     */
    private static function parseDecimal(string $raw): ?array
    {
        $ascii = preg_replace_callback('/[^\x00-\x7F]/u', static fn(array $m): string => SpringNumbers::javaDigits($m[0]) ?? $m[0], $raw);
        if ($ascii === null || preg_match('/^([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?[0-9]+))?$/D', $ascii, $m) !== 1) {
            return null;
        }
        $digits = $m[2] . ($m[3] ?? '');
        $exponent = self::parseInt($m[4] ?? '0');
        if ($digits === '' || $exponent === null) {
            return null;
        }
        $scale = strlen($m[3] ?? '') - $exponent;

        return $scale > 2147483647 || $scale < -2147483648 ? null : [$m[1] === '-', $digits, $scale];
    }
}
