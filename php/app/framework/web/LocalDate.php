<?php

declare(strict_types=1);

namespace app\framework\web;

/**
 * java.time.LocalDate 的取值（代码生成的 LocalDate 字段，库里是 DATE 列）：没有时区与时刻，响应照 yudao ObjectMapper 的
 * LocalDateSerializer（`write-dates-as-timestamps: true`）输出 `[年,月,日]`，与 LocalDateTime 的毫秒时间戳不同。
 * 年份范围与 Java 相同（±999999999），按公历外推；文本写法同 LocalDate#toString。
 */
final readonly class LocalDate implements \JsonSerializable
{
    public const int MIN_YEAR = -999_999_999;
    public const int MAX_YEAR = 999_999_999;
    public const int MIN_EPOCH_DAY = -365_243_219_162;
    public const int MAX_EPOCH_DAY = 365_241_780_471;

    private function __construct(
        public int $year,
        public int $month,
        public int $day,
    ) {}

    /**
     * LocalDate.of：年月日不合法时为 null（Java 抛 DateTimeException）。
     */
    public static function of(int $year, int $month, int $day): ?self
    {
        if ($year < self::MIN_YEAR || $year > self::MAX_YEAR || $month < 1 || $month > 12 || $day < 1
            || $day > self::lengthOfMonth($year, $month)) {
            return null;
        }

        return new self($year, $month, $day);
    }

    /**
     * LocalDate.ofEpochDay：超出范围时为 null。
     */
    public static function ofEpochDay(int $epochDay): ?self
    {
        if ($epochDay < self::MIN_EPOCH_DAY || $epochDay > self::MAX_EPOCH_DAY) {
            return null;
        }
        // 公历外推的日序换算（与 LocalDate#ofEpochDay 结果相同）：以 0000-03-01 为起点、400 年为一个周期；按 Howard Hinnant 的
        // civil_from_days 改写（https://howardhinnant.github.io/date_algorithms.html，作者声明捐入公有领域）
        $z = $epochDay + 719_468;
        $era = intdiv($z >= 0 ? $z : $z - 146_096, 146_097);
        $dayOfEra = $z - $era * 146_097;
        $yearOfEra = intdiv($dayOfEra - intdiv($dayOfEra, 1460) + intdiv($dayOfEra, 36_524) - intdiv($dayOfEra, 146_096), 365);
        $dayOfYear = $dayOfEra - (365 * $yearOfEra + intdiv($yearOfEra, 4) - intdiv($yearOfEra, 100));
        $shiftedMonth = intdiv(5 * $dayOfYear + 2, 153);
        $day = $dayOfYear - intdiv(153 * $shiftedMonth + 2, 5) + 1;
        $month = $shiftedMonth < 10 ? $shiftedMonth + 3 : $shiftedMonth - 9;
        $year = $yearOfEra + $era * 400 + ($month <= 2 ? 1 : 0);

        return new self($year, $month, $day);
    }

    /**
     * DateTimeFormatter.ISO_LOCAL_DATE（STRICT）：年份 4 位，超过 4 位必须带 `+`，负数带 `-`（`-0000` 不合法），最多 10 位；
     * 月、日各 2 位；只认 ASCII 数字。不合法时为 null。
     */
    public static function parse(string $text): ?self
    {
        if (preg_match('/^(?:([+-])([0-9]{4,10})|([0-9]{4}))-([0-9]{2})-([0-9]{2})\z/', $text, $m) !== 1) {
            return null;
        }
        if ($m[1] === '+' && strlen($m[2]) <= 4) {
            return null;
        }
        $digits = $m[1] === '' ? $m[3] : $m[2];
        if ($m[1] === '-' && trim($digits, '0') === '') {
            return null;
        }
        $year = (int) $digits;

        return self::of($m[1] === '-' ? -$year : $year, (int) $m[4], (int) $m[5]);
    }

    /**
     * DateTimeFormatter.ISO_LOCAL_DATE_TIME（STRICT）取日期部分：`日期T时:分[:秒[.0～9 位小数]]`，时 0～23、分秒 0～59。
     */
    public static function parseDateTime(string $text): ?self
    {
        $at = strpos($text, 'T');
        if ($at === false || preg_match('/^([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.[0-9]{0,9})?)?\z/', substr($text, $at + 1), $m) !== 1
            || (int) $m[1] > 23 || (int) $m[2] > 59 || (int) ($m[3] ?? 0) > 59) {
            return null;
        }

        return self::parse(substr($text, 0, $at));
    }

    /**
     * LocalDate#toString：年份绝对值小于 1000 时补足 4 位（负数带 `-`），大于 9999 时带 `+`。
     */
    public function toString(): string
    {
        $abs = abs($this->year);
        $year = match (true) {
            $abs < 1000 => ($this->year < 0 ? '-' : '') . sprintf('%04d', $abs),
            $this->year > 9999 => '+' . $this->year,
            default => (string) $this->year,
        };

        return sprintf('%s-%02d-%02d', $year, $this->month, $this->day);
    }

    /**
     * @return array{0: int, 1: int, 2: int}
     */
    public function jsonSerialize(): array
    {
        return [$this->year, $this->month, $this->day];
    }

    private static function lengthOfMonth(int $year, int $month): int
    {
        return match ($month) {
            2 => ($year & 3) === 0 && ($year % 100 !== 0 || $year % 400 === 0) ? 29 : 28,
            4, 6, 9, 11 => 30,
            default => 31,
        };
    }
}
