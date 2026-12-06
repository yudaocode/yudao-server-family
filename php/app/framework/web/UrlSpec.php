<?php

declare(strict_types=1);

namespace app\framework\web;

/**
 * Hibernate Validator `@URL` 的判定：先 `new java.net.URL(spec)`，解析失败即不通过（同 Go `javaURLValid`，样例取自
 * JDK 实跑）。只覆盖 JDK 内置协议与 URLStreamHandler#parseURL 的出错分支：
 * - 去掉首尾 <= U+0020 的字符与可选的 `url:` 前缀（不区分大小写）；`#` 之后是片段，不参与解析；
 * - 协议是第一个 `/` 之前、`:` 之前的部分（字母开头，其后字母、数字、`+`、`-`、`.`），须为 http、https、ftp、file、
 *   jar、mailto、jrt 之一；
 * - jar：须含 `!/`，`!/` 之前的部分本身是合法 URL；mailto：不再检查；
 * - 其余：协议后以 `//` 开头（不是 `////`）时取到下一个 `/` 或 `?` 为 authority：含多个 `@` 时不解析主机；`[` 开头须有
 *   `]`（下标大于 2）且中间是 IPv6 地址，`]` 之后只能是 `:端口`；端口按 Integer.parseInt（可带正负号、Unicode 十进制
 *   数字），为空时是 -1，小于 -1 不合法。
 */
final class UrlSpec
{
    private const array PROTOCOLS = ['http', 'https', 'ftp', 'file', 'jrt'];

    public static function isValid(string $spec): bool
    {
        $spec = self::trimControl($spec);
        if (strlen($spec) >= 4 && strcasecmp(substr($spec, 0, 4), 'url:') === 0) {
            $spec = substr($spec, 4);
        }
        $hash = strpos($spec, '#');
        if ($hash !== false) {
            $spec = substr($spec, 0, $hash);
        }
        $colon = strcspn($spec, ':/');
        if ($colon >= strlen($spec) || $spec[$colon] !== ':') {
            return false;
        }
        $protocol = substr($spec, 0, $colon);
        if (preg_match('/^[A-Za-z][A-Za-z0-9.+\-]*\z/', $protocol) !== 1) {
            return false;
        }
        $protocol = strtolower($protocol);
        $rest = substr($spec, $colon + 1);
        if (in_array($protocol, self::PROTOCOLS, true)) {
            return self::authorityValid($rest);
        }
        if ($protocol === 'jar') {
            $index = strpos($spec, '!/');

            return $index !== false && self::isValid(substr($spec, $colon + 1, $index - $colon - 1));
        }

        return $protocol === 'mailto';
    }

    /**
     * String#trim：去掉首尾码点不大于 U+0020 的字符。
     */
    private static function trimControl(string $value): string
    {
        return trim($value, implode('', array_map('chr', range(0, 32))));
    }

    private static function authorityValid(string $rest): bool
    {
        $question = strpos($rest, '?');
        if ($question !== false) {
            $rest = substr($rest, 0, $question);
        }
        if (str_starts_with($rest, '////') || !str_starts_with($rest, '//')) {
            return true;
        }
        $authority = substr($rest, 2);
        $slash = strpos($authority, '/');
        if ($slash !== false) {
            $authority = substr($authority, 0, $slash);
        }
        $host = $authority;
        $at = strpos($authority, '@');
        if ($at !== false) {
            if ($at !== strrpos($authority, '@')) {
                return true;
            }
            $host = substr($authority, $at + 1);
        }
        $port = '';
        if (str_starts_with($host, '[')) {
            $end = strpos($host, ']');
            if ($end === false || $end <= 2) {
                return false;
            }
            if (filter_var(substr($host, 1, $end - 1), FILTER_VALIDATE_IP, FILTER_FLAG_IPV6) === false) {
                return false;
            }
            $tail = substr($host, $end + 1);
            if ($tail !== '') {
                if ($tail[0] !== ':') {
                    return false;
                }
                $port = substr($tail, 1);
            }
        } else {
            $index = strpos($host, ':');
            if ($index !== false) {
                $port = substr($host, $index + 1);
            }
        }
        if ($port === '') {
            return true;
        }
        $value = self::parseJavaInt($port);

        return $value !== null && $value >= -1;
    }

    /**
     * Integer.parseInt(text)：可带一个 `+`、`-`，其后至少一个 Unicode 十进制数字（Character.digit）；越界返回 null。
     */
    public static function parseJavaInt(string $text): ?int
    {
        if (preg_match('/^([+-]?)(\p{Nd}+)\z/u', $text, $matches) !== 1) {
            return null;
        }
        $value = 0;
        foreach (mb_str_split($matches[2], 1, 'UTF-8') as $char) {
            $value = $value * 10 + self::digitValue(mb_ord($char, 'UTF-8'));
            if ($value > 2147483648) {
                return null;
            }
        }
        $value = $matches[1] === '-' ? -$value : $value;

        return $value > 2147483647 ? null : $value;
    }

    /**
     * Character.digit(ch, 10)：单个 Unicode 十进制数字（Nd）的值，其余字符为 null。
     */
    public static function javaDigit(string $char): ?int
    {
        if (preg_match('/^\p{Nd}\z/u', $char) !== 1) {
            return null;
        }

        return self::digitValue(mb_ord($char, 'UTF-8'));
    }

    /**
     * Unicode Nd 字符的数值：Nd 字符按 0–9 连续成组（组长都是 10 的倍数），按与组首的距离取模。
     */
    private static function digitValue(int $codePoint): int
    {
        $start = $codePoint;
        while ($start > 0) {
            $previous = mb_chr($start - 1, 'UTF-8');
            if ($previous === false || preg_match('/^\p{Nd}\z/u', $previous) !== 1) {
                break;
            }
            $start--;
        }

        return ($codePoint - $start) % 10;
    }
}
