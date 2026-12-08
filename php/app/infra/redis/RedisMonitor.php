<?php

declare(strict_types=1);

namespace app\infra\redis;

/**
 * RedisConvert#build 的命令统计部分。
 */
final class RedisMonitor
{
    /**
     * 按 Properties 的遍历顺序，command 取键里 `cmdstat_` 之后的部分（hutool subAfter，没有时为空串），calls、usec 取值里
     * `calls=`、`usec=` 第一次出现之后到其后第一个逗号之间的文本（hutool subBetween）按 Long#valueOf 解析；取不到或不是
     * 整数时 NumberFormatException，按系统异常。
     *
     * @param list<array{0: string, 1: string}> $stats
     * @return list<array{command: string, calls: int, usec: int}>
     */
    public static function buildCommandStats(array $stats): array
    {
        $result = [];
        foreach ($stats as [$key, $value]) {
            $calls = self::longValueOf(self::subBetween($value, 'calls=', ','));
            $usec = self::longValueOf(self::subBetween($value, 'usec=', ','));
            $pos = strpos($key, 'cmdstat_');
            $result[] = ['command' => $pos === false ? '' : substr($key, $pos + 8), 'calls' => $calls, 'usec' => $usec];
        }

        return $result;
    }

    private static function subBetween(string $text, string $before, string $after): ?string
    {
        $start = strpos($text, $before);
        if ($start === false) {
            return null;
        }
        $rest = substr($text, $start + strlen($before));
        $end = strpos($rest, $after);

        return $end === false ? null : substr($rest, 0, $end);
    }

    /**
     * Long#valueOf(String)：可带一个 + 或 - 号的十进制，溢出或含其它字符时 NumberFormatException。
     */
    private static function longValueOf(?string $text): int
    {
        if ($text === null) {
            throw new \InvalidArgumentException('NumberFormatException: Cannot parse null string: null');
        }
        // 前导零照常接受（Long#valueOf("007") 是 7）；FILTER_VALIDATE_INT 不认前导零，先去掉再判断范围
        if (preg_match('/^([+-]?)0*(\d+)$/D', $text, $match) === 1) {
            $value = filter_var(($match[1] === '-' ? '-' : '') . $match[2], FILTER_VALIDATE_INT);
            if ($value !== false) {
                return $value;
            }
        }

        throw new \InvalidArgumentException('NumberFormatException: For input string: "' . $text . '"');
    }
}
