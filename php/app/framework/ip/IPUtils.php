<?php

declare(strict_types=1);

namespace app\framework\ip;

/**
 * IP 归属地（Java framework.ip.core.utils.IPUtils）：数据是本目录的 ip2region.xdb（与 Java 同一份，只含 IPv4，区域
 * 字段是 area.csv 的地区编号，见 NOTICE），按整数 IP 的查询复用移植的官方 PHP 绑定（XdbSearcher）。
 *
 * 字符串输入按 Java 的规则转成整数（同 Go `framework/ip`）：`String#trim` 去掉首尾不大于 U+0020 的字符，再照
 * ip2region 2.7.0 Java 绑定的 `Searcher#checkIP` 按 `.` 拆分（`String#split` 丢弃末尾的空串）、必须 4 段，每段按
 * JDK 17 `Integer#parseInt`（可带一个 `+`、`-`，37 段 BMP 十进制数字）解析，大于 255 报错、负数不拦截（按 long 左移后
 * 取低 32 位）。IP 不合法（含 IPv6）、查不到、区域不是整数时抛 RuntimeException（Java 抛 Exception 或
 * NumberFormatException，都由全局异常处理按系统异常返回）。
 *
 * PHP-FPM 没有跨请求的内存，按文件模式查询（每次几次随机读），不像 Java 启动时把 4 MB 读进内存；结果相同。
 */
final class IPUtils
{
    private const string XDB_FILE = __DIR__ . '/ip2region.xdb';

    /** JDK 17 `Character#digit(c, 10)` 认可的 BMP 十进制数字：37 段、每段 10 个连续码点，这里是各段 0 的码点。 */
    public const array JAVA_DIGIT_ZEROS = [
        0x0030, 0x0660, 0x06F0, 0x07C0, 0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6,
        0x0D66, 0x0DE6, 0x0E50, 0x0ED0, 0x0F20, 0x1040, 0x1090, 0x17E0, 0x1810, 0x1946, 0x19D0, 0x1A80,
        0x1A90, 0x1B50, 0x1BB0, 0x1C40, 0x1C50, 0xA620, 0xA8D0, 0xA900, 0xA9D0, 0xA9F0, 0xAA50, 0xABF0,
        0xFF10,
    ];

    private const array SHIFT_INDEX = [24, 16, 8, 0];

    /**
     * IPUtils#getAreaId(String)：`Integer.parseInt(SEARCHER.search(ip.trim()))`。
     */
    public static function getAreaId(string $ip): int
    {
        $value = self::checkIp(self::javaTrim($ip));
        $searcher = XdbSearcher::newWithFileOnly(self::XDB_FILE);
        try {
            $region = $searcher->search($value);
        } finally {
            $searcher->close();
        }
        if ($region === null) {
            throw new \RuntimeException('ip2region 查不到该 IP 的区域：Cannot parse null string');
        }

        return self::parseJavaInt($region) ?? throw self::numberFormat($region);
    }

    /**
     * IPUtils#getArea(String)：编号不在 area.csv 里时为 null。
     */
    public static function getArea(string $ip): ?Area
    {
        return AreaUtils::getArea(self::getAreaId($ip));
    }

    /**
     * ip2region 2.7.0 `Searcher#checkIP`：返回无符号 32 位整数。
     */
    public static function checkIp(string $ip): int
    {
        $parts = explode('.', $ip);
        if (count($parts) > 1) {
            while ($parts !== [] && end($parts) === '') {
                array_pop($parts);
            }
        }
        if (count($parts) !== 4) {
            throw new \RuntimeException('invalid ip address `' . $ip . '`');
        }
        $value = 0;
        foreach ($parts as $i => $part) {
            $n = self::parseJavaInt($part) ?? throw self::numberFormat($part);
            if ($n > 255) {
                throw new \RuntimeException('ip part `' . $part . '` should be less then 256');
            }
            $value |= $n << self::SHIFT_INDEX[$i];
        }

        return $value & 0xFFFFFFFF;
    }

    /**
     * JDK 17 `Integer#parseInt(s, 10)`：可带一个 `+`、`-`，数字按 `Character#digit`（BMP 外的字符在 Java 里是代理对，
     * 不是数字；不合法的 UTF-8 也不是数字），超出 int 范围失败（返回 null）。与 Java 一样按负数累加。
     */
    public static function parseJavaInt(string $text): ?int
    {
        $negative = false;
        $digits = $text;
        if ($text !== '' && $text[0] < '0') {
            if ($text[0] === '-') {
                $negative = true;
            } elseif ($text[0] !== '+') {
                return null;
            }
            $digits = substr($text, 1);
        }
        if ($digits === '' || !mb_check_encoding($digits, 'UTF-8')) {
            return null;
        }
        $limit = $negative ? -2147483648 : -2147483647;
        $result = 0;
        foreach (mb_str_split($digits, 1, 'UTF-8') as $char) {
            $digit = self::javaDigit(mb_ord($char, 'UTF-8'));
            if ($digit === null) {
                return null;
            }
            $result = $result * 10 - $digit;
            if ($result < $limit) {
                return null;
            }
        }

        return $negative ? $result : -$result;
    }

    /**
     * `Character#digit(c, 10)`，不是十进制数字时为 null。
     */
    public static function javaDigit(int|false $codePoint): ?int
    {
        if ($codePoint === false) {
            return null;
        }
        foreach (self::JAVA_DIGIT_ZEROS as $zero) {
            if ($codePoint >= $zero && $codePoint < $zero + 10) {
                return $codePoint - $zero;
            }
        }

        return null;
    }

    /**
     * Java `String#trim`：去掉首尾不大于 U+0020 的字符（U+00A0、U+2003 等保留）。
     */
    private static function javaTrim(string $text): string
    {
        return trim($text, "\x00..\x20");
    }

    private static function numberFormat(string $text): \RuntimeException
    {
        return new \RuntimeException('For input string: "' . $text . '"');
    }
}
