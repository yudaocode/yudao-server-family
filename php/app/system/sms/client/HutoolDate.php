<?php

declare(strict_types=1);

namespace app\system\sms\client;

/**
 * Hutool Convert.toLocalDateTime 用到的 DateUtil.parse(CharSequence)，再取服务时区的墙上时间（同 Go `hutoolParseDate`）。
 *
 * 字符串里的时区偏移与 `Z` 被忽略，只取墙上时间（实测 Hutool 如此）；月、日、时等越界时与 Java 的宽松历法一样向后进位。
 * 支持：纯数字（yyyyMMddHHmmss、yyyyMMddHHmmssSSS、yyyyMMdd、HHmmss、13 位毫秒时间戳）、HH:mm(:ss)、带 T 的 ISO 形式、
 * yyyy-MM-dd[ HH:mm[:ss[.SSS]]] 及其 `/` `.` 年月日时分秒写法；RFC 2822 等其它写法按无法解析处理（Java 会解析）。
 * PHP 的时间精度到微秒。
 */
final class HutoolDate
{
    public static function parse(string $text, \DateTimeZone $zone, \DateTimeImmutable $now): ?\DateTimeImmutable
    {
        $text = str_replace(['日', '秒'], '', HutoolJson::trim($text));
        if ($text === '') {
            return null;
        }
        if (preg_match('/^[0-9]+\z/', $text) === 1) {
            return match (strlen($text)) {
                14 => self::date($zone, (int) substr($text, 0, 4), (int) substr($text, 4, 2), (int) substr($text, 6, 2), (int) substr($text, 8, 2), (int) substr($text, 10, 2), (int) substr($text, 12, 2), 0),
                17 => self::date($zone, (int) substr($text, 0, 4), (int) substr($text, 4, 2), (int) substr($text, 6, 2), (int) substr($text, 8, 2), (int) substr($text, 10, 2), (int) substr($text, 12, 2), (int) substr($text, 14, 3)),
                8 => self::date($zone, (int) substr($text, 0, 4), (int) substr($text, 4, 2), (int) substr($text, 6, 2), 0, 0, 0, 0),
                6 => self::date($zone, 1970, 1, 1, (int) substr($text, 0, 2), (int) substr($text, 2, 2), (int) substr($text, 4, 2), 0),
                13 => self::fromEpochMillis((int) $text, $zone),
                default => null,
            };
        }
        if (preg_match('/^\d{1,2}:\d{1,2}(:\d{1,2})?\z/', $text) === 1) {
            $parts = explode(':', $text);
            $today = $now->setTimezone($zone);

            return self::date($zone, (int) $today->format('Y'), (int) $today->format('n'), (int) $today->format('j'), (int) $parts[0], (int) $parts[1], (int) ($parts[2] ?? 0), 0);
        }
        if (str_contains($text, 'T')) {
            if (preg_match('/^(\d{4})-(\d{1,2})-(\d{1,2})T(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:\.(\d{1,6}))?/', $text, $m) !== 1) {
                return null;
            }

            // 毫秒位按数值读取，位数多时进位（".123456Z" 是 123456 毫秒）
            return self::date($zone, (int) $m[1], (int) $m[2], (int) $m[3], (int) $m[4], (int) $m[5], (int) ($m[6] ?? 0), (int) ($m[7] ?? 0));
        }
        // normalize：日期与时间只能各一段
        $fields = array_values(array_filter(
            array_map(HutoolJson::trim(...), explode(' ', $text)),
            static fn(string $field): bool => $field !== '',
        ));
        if ($fields === [] || count($fields) > 2) {
            return null;
        }
        $normalized = str_replace(['/', '.', '年', '月'], '-', $fields[0]);
        if (count($fields) === 2) {
            $time = str_replace(['时', '分', '秒'], ':', $fields[1]);
            if (str_ends_with($time, ':')) {
                $time = substr($time, 0, -1);
            }
            $normalized .= ' ' . str_replace(',', '.', $time);
        }
        if (preg_match('/^\d{4}-\d{1,2}-\d{1,2}(\s\d{1,2}:\d{1,2}(:\d{1,2})?(.\d{1,6})?)?\z/', $normalized) !== 1
            || preg_match('/^(\d{4})-(\d{1,2})-(\d{1,2})(?:\s(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:.(\d{1,6}))?)?/', $normalized, $m) !== 1) {
            return null;
        }
        $millis = 0;
        $dot = strpos($normalized, '.');
        if ($dot !== false && $dot > 0 && substr_count($normalized, ':') === 2) {
            $millis = (int) substr(substr($normalized, $dot + 1), 0, 3);
        }

        return self::date($zone, (int) $m[1], (int) $m[2], (int) $m[3], (int) ($m[4] ?? 0), (int) ($m[5] ?? 0), (int) ($m[6] ?? 0), $millis);
    }

    /**
     * 毫秒时间戳落在指定时区。
     */
    public static function fromEpochMillis(int $millis, \DateTimeZone $zone): \DateTimeImmutable
    {
        $seconds = intdiv($millis, 1000);
        $rest = $millis % 1000;
        if ($rest < 0) {
            $seconds--;
            $rest += 1000;
        }
        $time = (new \DateTimeImmutable('@' . $seconds))->setTimezone($zone);

        return $time->setTime((int) $time->format('G'), (int) $time->format('i'), (int) $time->format('s'), $rest * 1000);
    }

    /**
     * Go time.Date：各字段越界时进位（Java 宽松历法的结果相同）。
     */
    private static function date(\DateTimeZone $zone, int $year, int $month, int $day, int $hour, int $minute, int $second, int $millis): \DateTimeImmutable
    {
        $second += intdiv($millis, 1000);
        $millis %= 1000;

        return (new \DateTimeImmutable('now', $zone))->setDate($year, $month, $day)->setTime($hour, $minute, $second, $millis * 1000);
    }
}
