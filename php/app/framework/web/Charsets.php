<?php

declare(strict_types=1);

namespace app\framework\web;

/**
 * 按 Java 规则在字节与文本之间转换，只支持 UTF-8、ISO-8859-1、US-ASCII（与 Go `web.decodeCharset` 相同）。
 */
final class Charsets
{
    private const string REPLACEMENT = "\u{FFFD}";

    /**
     * 字符集名（ASCII 不区分大小写）对应的 UTF-8、ISO-8859-1、US-ASCII 规范名，其它为 null。名称与别名按固定 JDK 17
     * （17.0.17）`Charset#aliases()` 的全表（同 Go `web.charsetFamily`）。
     */
    public static function family(string $charset): ?string
    {
        if (preg_match('/[\x80-\xFF]/', $charset) === 1) {
            return null;
        }

        return match (strtolower($charset)) {
            'utf-8', 'utf8', 'unicode-1-1-utf-8' => 'UTF-8',
            'iso-8859-1', '819', '8859_1', 'ibm-819', 'ibm819', 'iso8859-1', 'iso8859_1', 'iso_8859-1',
            'iso_8859-1:1987', 'iso_8859_1', 'cp819', 'csisolatin1', 'iso-ir-100', 'l1', 'latin1' => 'ISO-8859-1',
            'us-ascii', '646', 'ansi_x3.4-1968', 'ansi_x3.4-1986', 'ascii', 'ibm367', 'iso646-us',
            'iso_646.irv:1991', 'ascii7', 'cp367', 'csascii', 'default', 'iso-ir-6', 'iso_646.irv:1983', 'us' => 'US-ASCII',
            default => null,
        };
    }

    /**
     * `new String(bytes, 字符集名)`：字符集不在上面三类时返回 null（Java 能解码 GBK 等，调用方保留原值）。
     */
    public static function decode(string $data, string $charset): ?string
    {
        return match (self::family($charset)) {
            'UTF-8' => self::decodeUtf8($data),
            'ISO-8859-1' => self::decodeLatin1($data),
            'US-ASCII' => preg_replace('/[\x80-\xFF]/', self::REPLACEMENT, $data) ?? '',
            default => null,
        };
    }

    /**
     * ISO-8859-1：每个字节就是一个码位。
     */
    public static function decodeLatin1(string $data): string
    {
        return preg_match('/[\x80-\xFF]/', $data) === 1 ? mb_convert_encoding($data, 'UTF-8', 'ISO-8859-1') : $data;
    }

    /**
     * Java UTF-8 解码器的替换方式：每个非法序列（malformedLength）替换为一个 U+FFFD，例如截断的 E4 B8、代理码 ED A0 80 都得到
     * 一个 U+FFFD，C0 AF 得到两个（同 Go `web.JavaUTF8`）。
     */
    public static function decodeUtf8(string $data): string
    {
        if (mb_check_encoding($data, 'UTF-8')) {
            return $data;
        }
        $out = '';
        $length = strlen($data);
        for ($i = 0; $i < $length;) {
            $size = self::validSequenceLength($data, $i, $length);
            if ($size > 0) {
                $out .= substr($data, $i, $size);
                $i += $size;
                continue;
            }
            $out .= self::REPLACEMENT;
            $i += self::malformedLength($data, $i, $length);
        }

        return $out;
    }

    /**
     * 按 Go 解码字符串的方式把文本整理成合法 UTF-8：每个非法字节各换成一个 U+FFFD（Go `[]rune(s)`）。
     */
    public static function scrubPerByte(string $text): string
    {
        if (mb_check_encoding($text, 'UTF-8')) {
            return $text;
        }
        $out = '';
        $length = strlen($text);
        for ($i = 0; $i < $length;) {
            $size = self::validSequenceLength($text, $i, $length);
            if ($size > 0) {
                $out .= substr($text, $i, $size);
                $i += $size;
                continue;
            }
            $out .= self::REPLACEMENT;
            $i++;
        }

        return $out;
    }

    /**
     * 从 offset 开始的合法 UTF-8 序列的字节数，不合法时为 0。
     */
    private static function validSequenceLength(string $data, int $offset, int $length): int
    {
        $lead = ord($data[$offset]);
        if ($lead < 0x80) {
            return 1;
        }
        [$need, $low, $high] = self::leadInfo($lead);
        if ($need === 0 || $offset + $need >= $length) {
            return 0;
        }
        for ($i = 1; $i <= $need; $i++) {
            $byte = ord($data[$offset + $i]);
            if ($byte < $low || $byte > $high) {
                return 0;
            }
            $low = 0x80;
            $high = 0xBF;
        }

        return $need + 1;
    }

    /**
     * 非法序列按 JDK 计的字节数：可以作为合法序列前缀的部分，至少为 1；代理码（ED A0..BF）按完整的三字节序列计。
     */
    private static function malformedLength(string $data, int $offset, int $length): int
    {
        $lead = ord($data[$offset]);
        [$need, $low, $high] = self::leadInfo($lead);
        if ($need === 0) {
            return 1;
        }
        if ($lead === 0xED) {
            $high = 0xBF;
        }
        $size = 1;
        for ($i = 1; $i <= $need && $offset + $i < $length; $i++) {
            $byte = ord($data[$offset + $i]);
            if ($byte < $low || $byte > $high) {
                break;
            }
            $size++;
            $low = 0x80;
            $high = 0xBF;
        }

        return $size;
    }

    /**
     * 首字节之后还需要的字节数与第二个字节的取值范围；不能作为首字节时需要数为 0。
     *
     * @return array{0: int, 1: int, 2: int}
     */
    private static function leadInfo(int $lead): array
    {
        return match (true) {
            $lead >= 0xC2 && $lead <= 0xDF => [1, 0x80, 0xBF],
            $lead === 0xE0 => [2, 0xA0, 0xBF],
            $lead === 0xED => [2, 0x80, 0x9F],
            $lead >= 0xE1 && $lead <= 0xEF => [2, 0x80, 0xBF],
            $lead === 0xF0 => [3, 0x90, 0xBF],
            $lead === 0xF4 => [3, 0x80, 0x8F],
            $lead >= 0xF1 && $lead <= 0xF3 => [3, 0x80, 0xBF],
            default => [0, 0, 0],
        };
    }
}
