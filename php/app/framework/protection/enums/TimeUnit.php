<?php

declare(strict_types=1);

namespace app\framework\protection\enums;

/**
 * 时间单位，对应 Java TimeUnit：幂等超时、限流窗口都以它换算。换算与 Java 一致，向下取整。
 */
enum TimeUnit
{
    case NANOSECONDS;
    case MICROSECONDS;
    case MILLISECONDS;
    case SECONDS;
    case MINUTES;
    case HOURS;
    case DAYS;

    /**
     * 对应 Java TimeUnit#toMillis。
     */
    public function toMillis(int $duration): int
    {
        return match ($this) {
            self::NANOSECONDS => intdiv($duration, 1_000_000),
            self::MICROSECONDS => intdiv($duration, 1_000),
            self::MILLISECONDS => $duration,
            self::SECONDS => $duration * 1_000,
            self::MINUTES => $duration * 60_000,
            self::HOURS => $duration * 3_600_000,
            self::DAYS => $duration * 86_400_000,
        };
    }

    /**
     * 对应 Java TimeUnit#toSeconds：不足 1 秒的部分舍去。
     */
    public function toSeconds(int $duration): int
    {
        return intdiv($this->toMillis($duration), 1_000);
    }
}
