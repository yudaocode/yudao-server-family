<?php

declare(strict_types=1);

namespace app\system\sms\client;

use app\framework\web\JavaCharsets;

/**
 * 渠道客户端用到的 JDK 与 Hutool 字符串、数字、时间语义（同 Go `javamap.go` 的对应函数，期望值来自 Java 探针）。
 */
final class JavaLang
{
    private const string HEX_UPPER = '0123456789ABCDEF';

    /**
     * String#trim：去掉首尾不大于 U+0020 的字符。
     */
    public static function trim(string $text): string
    {
        return trim($text, "\x00..\x20");
    }

    /**
     * text.split(" ").length：没有空格时为 1（含空串），否则去掉末尾的空串。
     */
    public static function splitSpaceLength(string $text): int
    {
        $parts = explode(' ', $text);
        if (count($parts) === 1) {
            return 1;
        }
        while ($parts !== [] && end($parts) === '') {
            array_pop($parts);
        }

        return count($parts);
    }

    /**
     * Hutool StrUtil.subBefore(text, " ", true)。
     */
    public static function subBeforeLastSpace(string $text): string
    {
        $pos = strrpos($text, ' ');

        return $pos === false ? $text : substr($text, 0, $pos);
    }

    /**
     * Hutool StrUtil.subAfter(text, " ", true)：没有空格或空格在末尾时为空串。
     */
    public static function subAfterLastSpace(string $text): string
    {
        $pos = strrpos($text, ' ');

        return $pos === false ? '' : substr($text, $pos + 1);
    }

    /**
     * URLEncoder.encode(text, UTF_8)：字母数字与 `.-*_` 原样，空格为 `+`，其余按 UTF-8 字节 %XX（大写）。
     */
    public static function urlEncode(string $text): string
    {
        $out = '';
        $length = strlen($text);
        for ($i = 0; $i < $length; $i++) {
            $c = $text[$i];
            if (ctype_alnum($c) || $c === '.' || $c === '-' || $c === '*' || $c === '_') {
                $out .= $c;
            } elseif ($c === ' ') {
                $out .= '+';
            } else {
                $byte = ord($c);
                $out .= '%' . self::HEX_UPPER[$byte >> 4] . self::HEX_UPPER[$byte & 0xF];
            }
        }

        return $out;
    }

    /**
     * 阿里云签名用的编码：表单编码后 `+`→`%20`、`*`→`%2A`、`%7E`→`~`。
     */
    public static function percentCode(string $text): string
    {
        return str_replace(['+', '*', '%7E'], ['%20', '%2A', '~'], self::urlEncode($text));
    }

    /**
     * Long.valueOf / Integer.valueOf(String) 的解析与异常文案（Character.digit 认 Unicode 十进制数字）；null 对应 Java null。
     */
    public static function parseInteger(?string $text, int $bits): int
    {
        if ($text === null) {
            throw JavaError::numberFormat('Cannot parse null string');
        }
        $fail = static fn(): JavaError => JavaError::numberFormat('For input string: "' . $text . '"');
        $chars = mb_str_split($text, 1, 'UTF-8');
        if ($chars === []) {
            throw $fail();
        }
        $negative = false;
        $start = 0;
        if ($chars[0] === '-' || $chars[0] === '+') {
            $negative = $chars[0] === '-';
            $start = 1;
            if (count($chars) === 1) {
                throw $fail();
            }
        }
        // Java Long#parseLong：按负数累加，避免正数上限溢出
        $limit = $bits === 64 ? ($negative ? PHP_INT_MIN : -PHP_INT_MAX) : ($negative ? -2147483648 : -2147483647);
        $multmin = intdiv($limit, 10);
        $result = 0;
        for ($i = $start, $count = count($chars); $i < $count; $i++) {
            $digit = self::digit($chars[$i]);
            if ($digit < 0 || $result < $multmin) {
                throw $fail();
            }
            $result *= 10;
            if ($result < $limit + $digit) {
                throw $fail();
            }
            $result -= $digit;
        }

        return $negative ? $result : -$result;
    }

    /**
     * Character.digit(ch, 10)：Unicode 十进制数字（Nd）的值，不是数字为 -1。Nd 的码位按 0～9 连续排列。
     */
    public static function digit(string $char): int
    {
        if (strlen($char) === 1) {
            return ctype_digit($char) ? (int) $char : -1;
        }
        if (preg_match('/^\p{Nd}\z/u', $char) !== 1) {
            return -1;
        }
        $code = mb_ord($char, 'UTF-8');
        $offset = 0;
        while (preg_match('/^\p{Nd}\z/u', (string) mb_chr($code - $offset - 1, 'UTF-8')) === 1) {
            $offset++;
        }

        return $offset % 10;
    }

    /**
     * Instant.parse(text) 之后取 UTC 的墙上时间（LocalDateTime.ofInstant(.., UTC)），结果在 UTC 时区。null 对应 Java null
     * （NullPointerException）。解析失败的异常消息里的下标只给出 0，Java 会给出实际出错的位置。精度到微秒。
     */
    public static function parseInstantUtc(?string $text): \DateTimeImmutable
    {
        if ($text === null) {
            throw JavaError::nullPointer('text');
        }
        $fail = static fn(): JavaError => new JavaError('DateTimeParseException', "Text '" . $text . "' could not be parsed at index 0");
        if (preg_match('/^([+-]\d{5,10}|[+-]?\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})(?:\.(\d{0,9}))?([Zz]|[+-]\d{2}:\d{2}(?::\d{2})?)\z/', $text, $m) !== 1) {
            throw $fail();
        }
        $year = (int) $m[1];
        if ($year > 1_000_000_000 || $year < -1_000_000_000) {
            throw $fail();
        }
        [$month, $day, $hour, $minute, $second] = [(int) $m[2], (int) $m[3], (int) $m[4], (int) $m[5], (int) $m[6]];
        $fraction = $m[7];
        $micros = $fraction === '' ? 0 : (int) substr(str_pad($fraction, 9, '0'), 0, 6);
        if ($month < 1 || $month > 12 || $day < 1 || $minute > 59 || $second > 60) {
            throw $fail();
        }
        // 闰秒 60 按 59 秒处理；24:00:00 是次日零点
        if ($second === 60) {
            $second = 59;
        }
        $extraDay = false;
        if ($hour === 24) {
            if ($minute !== 0 || $second !== 0 || $micros !== 0 || trim($fraction, '0') !== '') {
                throw $fail();
            }
            [$hour, $extraDay] = [0, true];
        } elseif ($hour > 23) {
            throw $fail();
        }
        $utc = new \DateTimeZone('UTC');
        $checked = (new \DateTimeImmutable('now', $utc))->setDate($year, $month, $day);
        if ((int) $checked->format('j') !== $day || (int) $checked->format('n') !== $month) {
            throw $fail();
        }
        $offset = 0;
        $zone = $m[8];
        if ($zone !== 'Z' && $zone !== 'z') {
            $sign = $zone[0] === '-' ? -1 : 1;
            [$offsetHour, $offsetMinute] = [(int) substr($zone, 1, 2), (int) substr($zone, 4, 2)];
            $offsetSecond = strlen($zone) === 9 ? (int) substr($zone, 7, 2) : 0;
            if ($offsetHour > 18 || $offsetMinute > 59 || $offsetSecond > 59 || ($offsetHour === 18 && ($offsetMinute > 0 || $offsetSecond > 0))) {
                throw $fail();
            }
            $offset = $sign * ($offsetHour * 3600 + $offsetMinute * 60 + $offsetSecond);
        }
        $result = $checked->setTime($hour, $minute, $second, $micros);
        if ($extraDay) {
            $result = $result->modify('+1 day');
        }

        return $result->modify(sprintf('%+d seconds', -$offset));
    }

    /**
     * 把 UTC 的墙上时间原样放进配置的时区（Java LocalDateTime 没有时区，库里按服务时区存取）。
     */
    public static function placeWallClock(\DateTimeImmutable $time, \DateTimeZone $zone): \DateTimeImmutable
    {
        $placed = (new \DateTimeImmutable('now', $zone))
            ->setDate((int) $time->format('Y'), (int) $time->format('n'), (int) $time->format('j'));

        return $placed->setTime((int) $time->format('G'), (int) $time->format('i'), (int) $time->format('s'), (int) $time->format('u'));
    }

    /**
     * HttpUtil.decodeParamMap(text, UTF_8)：不把 `+` 当空格，百分号序列非法时原样保留；带 `?` 时只取其后的部分，纯 URL
     * 为空；`&amp;` 当作 `&`；没有 `=` 的片段值为 null；键重复时后者覆盖。键是 PHP 数组键（数字文本会变成整数）。
     *
     * @return array<array-key, ?string>
     */
    public static function decodeParamMap(string $text): array
    {
        $result = [];
        if (HutoolJson::isBlank($text)) {
            return $result;
        }
        $question = strpos($text, '?');
        if ($question !== false) {
            $text = substr($text, $question + 1);
            if (HutoolJson::isBlank($text)) {
                return $result;
            }
        } elseif (str_starts_with($text, 'http://') || str_starts_with($text, 'https://')) {
            return $result;
        }
        $add = static function (?string $name, string $value) use (&$result): void {
            if ($name !== null) {
                $result[self::percentDecode($name)] = self::percentDecode($value);
            } else {
                $result[self::percentDecode($value)] = null;
            }
        };
        $name = null;
        $pos = 0;
        $length = strlen($text);
        for ($i = 0; $i < $length; $i++) {
            if ($text[$i] === '=') {
                if ($name === null) {
                    $name = substr($text, $pos, $i - $pos);
                    $pos = $i + 1;
                }
            } elseif ($text[$i] === '&') {
                $add($name, substr($text, $pos, $i - $pos));
                $name = null;
                if ($i + 4 < $length && substr($text, $i + 1, 4) === 'amp;') {
                    $i += 4;
                }
                $pos = $i + 1;
            }
        }
        $add($name, substr($text, $pos));

        return $result;
    }

    /**
     * Hutool URLDecoder.decode(text, UTF_8, false)：只解 %XX，`+` 不变，非法序列保持原样；解出的字节按
     * new String(bytes, UTF_8) 解码（不完整的多字节序列整体换成一个 U+FFFD）。
     */
    public static function percentDecode(string $text): string
    {
        if (!str_contains($text, '%')) {
            return $text;
        }
        $decoded = preg_replace_callback('/%([0-9A-Fa-f]{2})/', static fn(array $m): string => chr((int) hexdec($m[1])), $text);

        return JavaCharsets::decodeUtf8($decoded ?? $text);
    }
}
