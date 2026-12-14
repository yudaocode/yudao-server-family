<?php

declare(strict_types=1);

namespace app\framework\job\quartz;

/**
 * 照 java.util.GregorianCalendar 的宽松模式：set 只记下字段，get、getTimeInMillis 时按全部字段算出时刻（月份、日、
 * 时、分、秒溢出时进位），再从时刻回算字段。墙上时间按 ZoneInfo#getOffsetsByWall 换算：取最后一个「切换时刻 +
 * 切换后偏移 <= 墙上时间」的切换后偏移，所以夏令时开始时跳过的时刻按切换前的偏移解释（落到切换之后），回拨时
 * 重复的时刻取后一次。Quartz 计算的年份都在 1970 之后，不处理儒略历。
 *
 * 来源（按 OpenJDK 17 的可观察行为独立实现，不含 JDK 源码）：
 * - 宽松字段的进位、墙上时间换算规则、fixedDateOf（公历固定日公式，即 Reingold、Dershowitz《Calendrical
 *   Calculations》的 fixed-from-gregorian）照 Go 版 go/internal/framework/job/calendar.go 移植；
 * - 时刻拆回字段：Go 版用标准库 time，PHP 没有对应物，改为本类自写——时区的切换表取自 PHP 自带的时区库
 *   （DateTimeZone::getTransitions，含 POSIX 规则延伸的远期切换，每个时区每个进程算一次），天数换算年月日用
 *   civilFromDays（Howard Hinnant 的 civil_from_days，作者声明捐入公有领域，出处见同目录 NOTICE）。
 * 字段换算全部用整数运算。
 *
 * @internal 只供本目录使用
 */
final class JavaCalendar
{
    public const YEAR = 0;
    public const MONTH = 1;
    public const DAY_OF_MONTH = 2;
    public const HOUR_OF_DAY = 3;
    public const MINUTE = 4;
    public const SECOND = 5;
    public const MILLISECOND = 6;
    public const DAY_OF_WEEK = 7;

    private const DAY_MILLIS = 86_400_000;
    /** 1970-01-01 的固定日编号（Java CalendarUtils：0001-01-01 为 1）。 */
    private const EPOCH_FIXED_DATE = 719_163;
    /** 切换表的范围：取到 3002 年，Quartz 计算到 2999 年为止。 */
    private const TRANSITIONS_END = 32_566_752_000;

    /** @var array<string, array{list<int>, list<int>}> 时区名 => [切换时刻（毫秒）, 切换后偏移（毫秒）] */
    private static array $zones = [];

    /** @var list<int> 切换时刻（毫秒），首项为最小整数 */
    private array $starts;
    /** @var list<int> 各时段的偏移（毫秒） */
    private array $offsets;
    /** @var array<int, int> 年、月（0 起）、日、时、分、秒、毫秒 */
    private array $fields = [0, 0, 0, 0, 0, 0, 0];
    private int $millis = 0;
    private bool $dirty = false;

    public function __construct(\DateTimeZone $zone, int $millis)
    {
        [$this->starts, $this->offsets] = self::transitions($zone);
        $this->setTimeInMillis($millis);
    }

    /**
     * @return array{list<int>, list<int>}
     */
    private static function transitions(\DateTimeZone $zone): array
    {
        $name = $zone->getName();
        if (!isset(self::$zones[$name])) {
            $starts = [PHP_INT_MIN];
            $offsets = [];
            $list = $zone->getTransitions(PHP_INT_MIN, self::TRANSITIONS_END);
            if ($list === false || $list === []) {
                $offsets[] = $zone->getOffset(new \DateTimeImmutable('@0')) * 1000;
            } else {
                // 首项是起点时刻的状态，当作负无穷起的时段
                $offsets[] = $list[0]['offset'] * 1000;
                foreach (array_slice($list, 1) as $t) {
                    $starts[] = $t['ts'] * 1000;
                    $offsets[] = $t['offset'] * 1000;
                }
            }
            self::$zones[$name] = [$starts, $offsets];
        }

        return self::$zones[$name];
    }

    public function setTimeInMillis(int $millis): void
    {
        $this->millis = $millis;
        [$days, $timeOfDay] = $this->localDay($millis);
        [$y, $m, $d] = self::civilFromDays($days);
        $this->fields = [$y, $m - 1, $d, intdiv($timeOfDay, 3_600_000), intdiv($timeOfDay, 60_000) % 60,
            intdiv($timeOfDay, 1000) % 60, $timeOfDay % 1000];
        $this->dirty = false;
    }

    public function set(int $field, int $value): void
    {
        $this->fields[$field] = $value;
        $this->dirty = true;
    }

    public function get(int $field): int
    {
        if ($this->dirty) {
            $this->setTimeInMillis($this->computeTime());
        }
        if ($field === self::DAY_OF_WEEK) {
            return self::floorMod($this->localDay($this->millis)[0] + 4, 7) + 1; // 1970-01-01 是周四，SUNDAY = 1
        }

        return $this->fields[$field];
    }

    /**
     * 时刻的本地日期（1970-01-01 起的天数）与当天的毫秒；先按 UTC 拆分再加偏移，时刻接近整数边界时也不溢出。
     *
     * @return array{int, int}
     */
    private function localDay(int $millis): array
    {
        $days = self::floorDiv($millis, self::DAY_MILLIS);
        $timeOfDay = $millis - $days * self::DAY_MILLIS + $this->offsets[$this->periodAt($millis)];
        $days += self::floorDiv($timeOfDay, self::DAY_MILLIS);

        return [$days, self::floorMod($timeOfDay, self::DAY_MILLIS)];
    }

    public function getTimeInMillis(): int
    {
        return $this->dirty ? $this->computeTime() : $this->millis;
    }

    /**
     * GregorianCalendar#computeTime 的宽松换算。字段的取值都在 int 范围内，只有换算成毫秒时可能超出 long：与 Java、
     * Go 一样按补码回绕（如小时字段为 -2^31 时，见 Quartz 差分的年份边界样本）。
     */
    private function computeTime(): int
    {
        $f = $this->fields;
        $year = $f[self::YEAR] + self::floorDiv($f[self::MONTH], 12);
        $month = self::floorMod($f[self::MONTH], 12);
        $fixedDate = self::fixedDateOf($year, $month + 1) + $f[self::DAY_OF_MONTH] - 1;
        $timeOfDay = (($f[self::HOUR_OF_DAY] * 60 + $f[self::MINUTE]) * 60 + $f[self::SECOND]) * 1000
            + $f[self::MILLISECOND];
        $fixedDate += intdiv($timeOfDay, self::DAY_MILLIS);
        $timeOfDay %= self::DAY_MILLIS;
        while ($timeOfDay < 0) {
            $timeOfDay += self::DAY_MILLIS;
            $fixedDate--;
        }
        $wall = self::wrapAdd(self::wrapMul($fixedDate - self::EPOCH_FIXED_DATE, self::DAY_MILLIS), $timeOfDay);

        return self::wrapAdd($wall, -$this->wallOffset($wall));
    }

    /** long 加法，溢出时按补码回绕。 */
    private static function wrapAdd(int $a, int $b): int
    {
        // 同号相加才会溢出：正溢出时结果为 a + b - 2^64，负溢出时为 a + b + 2^64
        if ($b > 0 && $a > PHP_INT_MAX - $b) {
            return ($a + PHP_INT_MIN) + ($b + PHP_INT_MIN);
        }
        if ($b < 0 && $a < PHP_INT_MIN - $b) {
            return ($a - PHP_INT_MIN) + ($b - PHP_INT_MIN);
        }

        return $a + $b;
    }

    /** long 乘以正的常数，溢出时按补码回绕（倍加法）。 */
    private static function wrapMul(int $a, int $k): int
    {
        $bound = intdiv(PHP_INT_MAX, $k);
        if ($a <= $bound && $a >= -$bound) {
            return $a * $k;
        }
        $result = 0;
        for (; $k > 0; $k >>= 1) {
            if (($k & 1) === 1) {
                $result = self::wrapAdd($result, $a);
            }
            $a = self::wrapAdd($a, $a);
        }

        return $result;
    }

    /**
     * 墙上时间 wall（按 UTC 解释的毫秒）对应的总偏移：最后一个满足「切换时刻 + 切换后偏移 <= wall」的时段的偏移
     * （Java ZoneInfo#getTransitionIndex 的 WALL_TIME）。从 wall 之前两天所在的时段起向后找（同 Go，至多 16 个时段），
     * 任何时区的偏移都不超过一天，起点所在的时段一定满足条件。
     */
    private function wallOffset(int $wall): int
    {
        $index = $this->periodAt(self::wrapAdd($wall, -2 * self::DAY_MILLIS));
        $offset = $this->offsets[$index];
        $count = count($this->starts);
        for ($j = $index + 1, $end = min($index + 17, $count); $j < $end; $j++) {
            if ($this->starts[$j] + $this->offsets[$j] > $wall) {
                break;
            }
            $offset = $this->offsets[$j];
        }

        return $offset;
    }

    /** 时刻所在时段的下标：最后一个切换时刻不大于它的。 */
    private function periodAt(int $millis): int
    {
        $lo = 0;
        $hi = count($this->starts) - 1;
        while ($lo < $hi) {
            $mid = ($lo + $hi + 1) >> 1;
            if ($this->starts[$mid] <= $millis) {
                $lo = $mid;
            } else {
                $hi = $mid - 1;
            }
        }

        return $lo;
    }

    /** 公历 year 年 month（1 起）月 1 日的固定日编号。 */
    private static function fixedDateOf(int $year, int $month): int
    {
        $prev = $year - 1;
        $days = 365 * $prev + self::floorDiv($prev, 4) - self::floorDiv($prev, 100) + self::floorDiv($prev, 400)
            + intdiv(367 * $month - 362, 12);
        if ($month > 2) {
            $days -= self::isLeap($year) ? 1 : 2;
        }

        return $days + 1;
    }

    private static function isLeap(int $year): bool
    {
        return self::floorMod($year, 4) === 0 && (self::floorMod($year, 100) !== 0 || self::floorMod($year, 400) === 0);
    }

    /**
     * 1970-01-01 起的天数换算成公历年、月（1 起）、日（Howard Hinnant 的 civil_from_days）。
     *
     * @return array{int, int, int}
     */
    private static function civilFromDays(int $days): array
    {
        $z = $days + 719_468;
        $era = self::floorDiv($z, 146_097);
        $doe = $z - $era * 146_097;
        $yoe = intdiv($doe - intdiv($doe, 1460) + intdiv($doe, 36_524) - intdiv($doe, 146_096), 365);
        $doy = $doe - (365 * $yoe + intdiv($yoe, 4) - intdiv($yoe, 100));
        $mp = intdiv(5 * $doy + 2, 153);
        $d = $doy - intdiv(153 * $mp + 2, 5) + 1;
        $m = $mp < 10 ? $mp + 3 : $mp - 9;

        return [$yoe + $era * 400 + ($m <= 2 ? 1 : 0), $m, $d];
    }

    public static function floorDiv(int $a, int $b): int
    {
        $q = intdiv($a, $b);
        if ($a % $b !== 0 && (($a < 0) !== ($b < 0))) {
            $q--;
        }

        return $q;
    }

    public static function floorMod(int $a, int $b): int
    {
        return $a - self::floorDiv($a, $b) * $b;
    }
}
