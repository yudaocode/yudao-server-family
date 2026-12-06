<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * MagicDetector.parse 与 decodeValue、decodeString：把 `<match>` 的 offset、value、mask 属性解码成 MagicDetector。
 */
final class MagicParser
{
    /**
     * MagicDetector.parse：offset 形如 `0` 或 `0:8192`，value 与 mask 按 type 解码。
     */
    public static function parse(string $kind, ?string $offset, ?string $value, ?string $mask): MagicDetector
    {
        $start = 0;
        $end = 0;
        if ($offset !== null) {
            $colon = strpos($offset, ':');
            if ($colon === false) {
                $start = $end = self::int($offset);
            } else {
                $start = self::int(substr($offset, 0, $colon));
                $end = self::int(substr($offset, $colon + 1));
            }
        }
        $pattern = self::decodeValue($value, $kind);
        $maskBytes = $mask !== null ? self::decodeValue($mask, $kind) : null;
        if ($pattern === null) {
            throw new \RuntimeException('filetype: Magic match pattern is null');
        }

        return new MagicDetector($pattern, $maskBytes ?? '', $kind === 'regex', $kind === 'stringignorecase', $start, $end);
    }

    private static function int(string $s, int $base = 10, int $bits = 32): int
    {
        return JavaStrings::parseInt($s, $base, $bits)
            ?? throw new \RuntimeException('filetype: strconv.ParseInt: parsing "' . $s . '": invalid syntax');
    }

    /**
     * MagicDetector.decodeValue：按类型把 XML 里的文本值解码成字节。值或类型缺失时返回 null（由构造器报错）。
     */
    public static function decodeValue(?string $value, string $kind): ?string
    {
        if ($value === null) {
            return null;
        }
        $tmp = $value;
        $radix = 8;
        if (str_starts_with($value, '0x')) {
            $tmp = substr($value, 2);
            $radix = 16;
        }

        return match ($kind) {
            'string', 'regex', 'unicodeLE', 'unicodeBE' => self::decodeString($value, $kind),
            'stringignorecase' => self::decodeString(JavaStrings::toLower($value), $kind),
            'byte' => $tmp,
            'host16', 'little16' => self::bytesLe(self::int($tmp, $radix), 2),
            'big16' => strrev(self::bytesLe(self::int($tmp, $radix), 2)),
            'host32', 'little32' => self::bytesLe(self::int($tmp, $radix, 64), 4),
            'big32' => strrev(self::bytesLe(self::int($tmp, $radix, 64), 4)),
            default => null,
        };
    }

    private static function bytesLe(int $v, int $count): string
    {
        $out = '';
        for ($k = 0; $k < $count; $k++) {
            $out .= chr(($v >> (8 * $k)) & 0xFF);
        }

        return $out;
    }

    /**
     * MagicDetector.decodeString：支持 `0x` 十六进制串，以及 `\\`、`\xHH`、`\r`、`\n` 和八进制转义；
     * 其它反斜杠序列按 Java 原实现处理（例如 `\t` 会得到一个 0 字节再接字母 t）。
     */
    private static function decodeString(string $value, string $kind): string
    {
        if (str_starts_with($value, '0x')) {
            $out = '';
            for ($k = 0, $n = intdiv(strlen($value) - 2, 2); $k < $n; $k++) {
                $out .= chr(self::int(substr($value, 2 + $k * 2, 2), 16) & 0xFF);
            }

            return $out;
        }
        $u = JavaStrings::utf16Units($value);
        $len = count($u);
        $chars = [];
        for ($i = 0; $i < $len; $i++) {
            if ($u[$i] !== 0x5C) {
                $chars[] = $u[$i];

                continue;
            }
            if ($i + 1 >= $len) {
                throw new \RuntimeException('filetype: magic 值以反斜杠结尾');
            }
            switch ($u[$i + 1]) {
                case 0x5C:
                    $chars[] = 0x5C;
                    $i++;
                    break;
                case 0x78: // x
                    if ($i + 4 > $len) {
                        throw new \RuntimeException('filetype: magic 值的 \x 转义不完整');
                    }
                    $chars[] = self::int(JavaStrings::fromUtf16Units(array_slice($u, $i + 2, 2)), 16) & 0xFFFF;
                    $i += 3;
                    break;
                case 0x72: // r
                    $chars[] = 0x0D;
                    $i++;
                    break;
                case 0x6E: // n
                    $chars[] = 0x0A;
                    $i++;
                    break;
                default:
                    $j = $i + 1;
                    while ($j < $i + 4 && $j < $len && JavaStrings::isDigit($u[$j])) {
                        $j++;
                    }
                    // Short.decode("0" + digits)：八进制，取低 8 位；出现 8、9 时 Java 抛 NumberFormatException
                    $v = self::int('0' . JavaStrings::fromUtf16Units(array_slice($u, $i + 1, $j - ($i + 1))), 8) & 0xFF;
                    $chars[] = ($v >= 0x80 ? $v - 0x100 : $v) & 0xFFFF;
                    $i = $j - 1;
            }
        }
        $out = '';
        foreach ($chars as $c) {
            $out .= match ($kind) {
                'unicodeLE' => chr($c & 0xFF) . chr(($c >> 8) & 0xFF),
                'unicodeBE' => chr(($c >> 8) & 0xFF) . chr($c & 0xFF),
                default => chr($c & 0xFF),
            };
        }

        return $out;
    }
}
