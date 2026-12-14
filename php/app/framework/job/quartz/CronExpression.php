<?php

/*
 * 本文件改写自 Quartz 2.5.2（org.quartz-scheduler:quartz:2.5.2）的 org/quartz/CronExpression.java：
 *
 *   All content copyright Terracotta, Inc., unless otherwise indicated. All rights reserved.
 *   Copyright IBM Corp. 2024, 2025
 *
 * Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
 * with the License. A copy of the License is in the LICENSE file of this directory, or at
 * http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
 * either express or implied. See the License for the specific language governing permissions and limitations
 * under the License.
 *
 * 改写声明：yudao-server-family 项目于 2026 年照 Go 版 go/internal/framework/job/cron.go、cron_next.go（解析、校验与
 * getTimeAfter）改写为 PHP，并为年份字段与整个表达式的展开加了上限；改动明细与归属见同目录 NOTICE。
 */

declare(strict_types=1);

namespace app\framework\job\quartz;

/**
 * Quartz 2.5.2 的 org.quartz.CronExpression：解析、校验与下一次触发时间，与 Java 逐条一致（差分样本见
 * tests/Unit/framework/job/CronExpressionTest.php），包括它的已知怪癖：月份与星期名称之后的步长被忽略、跨界范围、
 * 「L」「W」「#」的组合、99 与 98 被当作「*」与「?」的标记、夏令时切换时按 Java Calendar 的宽松换算、int 运算溢出回绕。
 *
 * 照 Go 版 go/internal/framework/job 逐段移植；Java String 的 UTF-16 下标与 toUpperCase(Locale.US)、Character#digit 由
 * JavaString、JavaChars 提供，Calendar 由 JavaCalendar 提供。Apache-2.0，许可全文与 NOTICE 见同目录。
 */
final class CronExpression
{
    private const SECOND = 0;
    private const MINUTE = 1;
    private const HOUR = 2;
    private const DAY_OF_MONTH = 3;
    private const MONTH = 4;
    private const DAY_OF_WEEK = 5;
    private const YEAR = 6;

    private const ALL_SPEC_INT = 99; // '*'
    private const NO_SPEC_INT = 98; // '?'
    private const MAX_LAST_DAY_OFFSET = 30;
    private const LAST_DAY_OFFSET_START = 32; // "L-30"
    private const LAST_DAY_OFFSET_END = self::LAST_DAY_OFFSET_START + self::MAX_LAST_DAY_OFFSET; // "L"

    private const MONTHS = ['JAN' => 0, 'FEB' => 1, 'MAR' => 2, 'APR' => 3, 'MAY' => 4, 'JUN' => 5, 'JUL' => 6, 'AUG' => 7,
        'SEP' => 8, 'OCT' => 9, 'NOV' => 10, 'DEC' => 11];
    private const DAYS = ['SUN' => 1, 'MON' => 2, 'TUE' => 3, 'WED' => 4, 'THU' => 5, 'FRI' => 6, 'SAT' => 7];

    /**
     * 解析的表达式长度上限（字节）。Quartz 不限长度；infra_job.cron_expression 是 varchar(32)，远超它的表达式 Java
     * 能解析时同样在写库时失败。这里先于分词拒绝，分词与逐段校验的工作量随之有界（同 Go）。
     */
    public const MAX_EXPRESSION_LENGTH = 64 << 10;

    /**
     * 整个表达式解析时展开的迭代上限（按 Java 循环的迭代次数，单个取值计 1 次），各字段、各段累计；「L」「W」「#」等
     * 不经 addToSet 的日历取值同样每个计 1 次。超过上限的表达式 Java 耗尽内存、不终止或耗时随长度增长，这里一律按
     * 表达式不正确拒绝（同 Go）。
     */
    public const MAX_EXPAND_STEPS = 1 << 20;

    /**
     * getTimeAfter 每轮先判断年份大于 2999 即返回 null，年份字段大于它的取值取哪一个结果都相同，统一记为哨兵
     * YEAR_BEYOND，不保存原值；不大于 0 的取值永远用不到，跳过（同 Go）。
     */
    private const MAX_RELEVANT_YEAR = 2999;
    public const YEAR_BEYOND = self::MAX_RELEVANT_YEAR + 1;

    private static ?int $defaultMaxYear = null;

    private SortedIntSet $seconds;
    private SortedIntSet $minutes;
    private SortedIntSet $hours;
    private SortedIntSet $daysOfMonth;
    private SortedIntSet $nearestWeekdays;
    private SortedIntSet $months;
    private SortedIntSet $daysOfWeek;
    private SortedIntSet $years;
    private bool $lastDayOfWeek = false;
    private int $nthDayOfWeek = 0;
    /** 解析时已展开的迭代次数（全表达式累计，见 MAX_EXPAND_STEPS） */
    private int $expandSteps = 0;

    private function __construct(private readonly string $expression, private readonly int $maxYear)
    {
        $this->seconds = new SortedIntSet();
        $this->minutes = new SortedIntSet();
        $this->hours = new SortedIntSet();
        $this->daysOfMonth = new SortedIntSet();
        $this->nearestWeekdays = new SortedIntSet();
        $this->months = new SortedIntSet();
        $this->daysOfWeek = new SortedIntSet();
        $this->years = new SortedIntSet();
    }

    /**
     * new CronExpression(expression)：先按 Locale.US 转大写再解析。
     *
     * @param int|null $maxYear CronExpression.MAX_YEAR，默认为本进程第一次解析时的年份加 100（Java 为类加载时）；
     *                          与固定的 Java 实跑结果对照时指定
     *
     * @throws InvalidCronException 不能解析
     */
    public static function parse(string $expression, ?int $maxYear = null): self
    {
        $cron = new self($expression, $maxYear ?? (self::$defaultMaxYear ??= (int) date('Y') + 100));
        if (strlen($expression) > self::MAX_EXPRESSION_LENGTH) {
            throw new InvalidCronException('Expression is too long');
        }
        try {
            $cron->buildExpression(JavaString::upperUS($expression));
        } catch (QuartzParseError $e) {
            throw new InvalidCronException($e->getMessage(), $e);
        } catch (JavaRuntimeError $e) {
            throw new InvalidCronException('java.lang.' . $e->getMessage(), $e);
        }

        return $cron;
    }

    /** CronExpression#isValidExpression。 */
    public static function isValid(string $expression): bool
    {
        try {
            self::parse($expression);

            return true;
        } catch (InvalidCronException) {
            return false;
        }
    }

    public function getExpression(): string
    {
        return $this->expression;
    }

    /** 解析时展开的迭代次数（测试核对展开预算用）。 */
    public function getExpandSteps(): int
    {
        return $this->expandSteps;
    }

    /**
     * 年份字段的取值（升序，大于 2999 的记为 YEAR_BEYOND；测试核对用）。
     *
     * @return list<int>
     */
    public function getYears(): array
    {
        return $this->years->values;
    }

    /**
     * CronExpression#getNextValidTimeAfter：after 之后（不含）的下一次触发时刻，按 zone 的墙上时间计算，不处理毫秒。
     * 没有更多触发时间时返回 null。
     *
     * @throws CronComputeException Quartz 计算时抛出的运行时异常（如某个字段的取值集合为空）
     */
    public function nextValidTimeAfter(\DateTimeInterface $after, \DateTimeZone $zone): ?\DateTimeImmutable
    {
        $millis = $this->nextAfterMillis(self::toMillis($after), $zone);

        return $millis === null ? null : self::fromMillis($millis, $zone);
    }

    /**
     * 同 nextValidTimeAfter，时刻为 Unix 毫秒。
     *
     * @throws CronComputeException
     */
    public function nextAfterMillis(int $afterMillis, \DateTimeZone $zone): ?int
    {
        try {
            return $this->timeAfter($afterMillis, $zone);
        } catch (JavaRuntimeError $e) {
            throw new CronComputeException($this->expression, $e->getMessage(), $e);
        }
    }

    /**
     * CronUtils#getNextTimes：从 now 起连续 n 个触发时刻，没有更多时提前结束。
     *
     * @return list<\DateTimeImmutable>
     *
     * @throws CronComputeException
     */
    public function nextTimes(\DateTimeInterface $now, int $n, \DateTimeZone $zone): array
    {
        $times = [];
        $at = self::toMillis($now);
        for ($k = 0; $k < $n; $k++) {
            $next = $this->nextAfterMillis($at, $zone);
            if ($next === null) {
                break;
            }
            $times[] = self::fromMillis($next, $zone);
            $at = $next;
        }

        return $times;
    }

    private static function toMillis(\DateTimeInterface $time): int
    {
        return $time->getTimestamp() * 1000 + intdiv((int) $time->format('u'), 1000);
    }

    private static function fromMillis(int $millis, \DateTimeZone $zone): \DateTimeImmutable
    {
        $seconds = JavaCalendar::floorDiv($millis, 1000);
        $time = \DateTimeImmutable::createFromFormat('U.u', sprintf('%d.%06d', $seconds, ($millis - $seconds * 1000) * 1000));
        if ($time === false) {
            throw new \RuntimeException('无法表示的时刻：' . $millis);
        }

        return $time->setTimezone($zone);
    }

    // ========== 解析（cron.go） ==========

    private function set(int $field): SortedIntSet
    {
        return match ($field) {
            self::SECOND => $this->seconds,
            self::MINUTE => $this->minutes,
            self::HOUR => $this->hours,
            self::DAY_OF_MONTH => $this->daysOfMonth,
            self::MONTH => $this->months,
            self::DAY_OF_WEEK => $this->daysOfWeek,
            default => $this->years,
        };
    }

    /**
     * @param list<int> $expression
     *
     * @throws QuartzParseError|JavaRuntimeError
     */
    private function buildExpression(array $expression): void
    {
        $exprOn = self::SECOND;
        $tokens = JavaString::tokens($expression, " \t");
        if (count($tokens) > 7) {
            throw new QuartzParseError('Invalid expression has too many terms');
        }
        foreach ($tokens as $token) {
            if ($exprOn > self::YEAR) {
                break;
            }
            $expr = JavaString::trim($token);
            if ($exprOn === self::DAY_OF_WEEK && JavaString::indexOf($expr, ord('L'), 0) !== -1 && count($expr) > 1
                && JavaString::indexOf($expr, ord(','), 0) !== -1) {
                throw new QuartzParseError("Support for specifying 'L' with other days of the week is not implemented");
            }
            if ($exprOn === self::DAY_OF_WEEK && JavaString::indexOf($expr, ord('#'), 0) !== -1
                && JavaString::indexOf($expr, ord('#'), JavaString::indexOf($expr, ord('#'), 0) + 1) !== -1) {
                throw new QuartzParseError('Support for specifying multiple "nth" days is not implemented.');
            }
            foreach (JavaString::tokens($expr, ',') as $v) {
                $this->storeExpressionVals(0, $v, $exprOn);
            }
            $exprOn++;
        }
        if ($exprOn <= self::DAY_OF_WEEK) {
            throw new QuartzParseError('Unexpected end of expression.');
        }
        if ($exprOn <= self::YEAR) {
            $this->storeExpressionVals(0, [ord('*')], self::YEAR);
        }
        $dayOfMSpec = !$this->daysOfMonth->contains(self::NO_SPEC_INT);
        $dayOfWSpec = !$this->daysOfWeek->contains(self::NO_SPEC_INT);
        if ((!$dayOfMSpec || $dayOfWSpec) && (!$dayOfWSpec || $dayOfMSpec)) {
            throw new QuartzParseError('Support for specifying both a day-of-week AND a day-of-month parameter is not implemented.');
        }
    }

    /**
     * @param list<int> $s
     */
    private static function skipWhiteSpace(int $i, array $s): int
    {
        $n = count($s);
        while ($i < $n && ($s[$i] === 0x20 || $s[$i] === 0x09)) {
            $i++;
        }

        return $i;
    }

    /**
     * @param list<int> $s
     *
     * @throws QuartzParseError|JavaRuntimeError
     */
    private function storeExpressionVals(int $pos, array $s, int $type): int
    {
        $incr = 0;
        $i = self::skipWhiteSpace($pos, $s);
        $len = count($s);
        if ($i >= $len) {
            return $i;
        }
        $ch = JavaString::charAt($s, $i);
        if ($ch >= ord('A') && $ch <= ord('Z') && !JavaString::equalsAscii($s, 'L') && !JavaString::equalsAscii($s, 'LW')
            && !JavaString::isLastDayToken($s)) {
            $sub = JavaString::toUtf8(JavaString::substring($s, $i, $i + 3));
            $sval = -1;
            $eval = -1;
            switch ($type) {
                case self::MONTH:
                    $sval = (self::MONTHS[$sub] ?? -1) + 1;
                    if ($sval <= 0) {
                        throw new QuartzParseError("Invalid Month value: '" . $sub . "'");
                    }
                    if ($len > $i + 3) {
                        $ch = JavaString::charAt($s, $i + 3);
                        if ($ch === ord('-')) {
                            $i += 4;
                            $sub = JavaString::toUtf8(JavaString::substring($s, $i, $i + 3));
                            $eval = (self::MONTHS[$sub] ?? -1) + 1;
                            if ($eval <= 0) {
                                throw new QuartzParseError("Invalid Month value: '" . $sub . "'");
                            }
                        }
                    }
                    break;
                case self::DAY_OF_WEEK:
                    $sval = self::DAYS[$sub] ?? -1;
                    if ($sval < 0) {
                        throw new QuartzParseError("Invalid Day-of-Week value: '" . $sub . "'");
                    }
                    if ($len > $i + 3) {
                        $ch = JavaString::charAt($s, $i + 3);
                        if ($ch === ord('-')) {
                            $i += 4;
                            $sub = JavaString::toUtf8(JavaString::substring($s, $i, $i + 3));
                            $eval = self::DAYS[$sub] ?? -1;
                            if ($eval < 0) {
                                throw new QuartzParseError("Invalid Day-of-Week value: '" . $sub . "'");
                            }
                        } elseif ($ch === ord('#')) {
                            $i += 4;
                            $this->nthDayOfWeek = self::parseNth($s, $i);
                        } elseif ($ch === ord('L')) {
                            $this->lastDayOfWeek = true;
                            $i++;
                        }
                    }
                    break;
                default:
                    throw new QuartzParseError("Illegal characters for this position: '" . $sub . "'");
            }
            if ($eval !== -1) {
                $incr = 1;
            }
            $this->addToSet($sval, $eval, $incr, $type);

            return $i + 3;
        }

        if ($ch === ord('?')) {
            $i++;
            if ($i + 1 < $len && JavaString::charAt($s, $i) !== 0x20 && JavaString::charAt($s, $i + 1) !== 0x09) {
                throw new QuartzParseError("Illegal character after '?'");
            }
            if ($type !== self::DAY_OF_WEEK && $type !== self::DAY_OF_MONTH) {
                throw new QuartzParseError("'?' can only be specified for Day-of-Month or Day-of-Week.");
            }
            if ($type === self::DAY_OF_WEEK && !$this->daysOfMonth->isEmpty()
                && $this->daysOfMonth->last() === self::NO_SPEC_INT) {
                throw new QuartzParseError("'?' can only be specified for Day-of-Month -OR- Day-of-Week.");
            }
            $this->addToSet(self::NO_SPEC_INT, -1, 0, $type);

            return $i;
        }

        if ($ch === ord('*') || $ch === ord('/')) {
            if ($ch === ord('*') && $i + 1 >= $len) {
                $this->addToSet(self::ALL_SPEC_INT, -1, $incr, $type);

                return $i + 1;
            }
            if ($ch === ord('/') && ($i + 1 >= $len || JavaString::charAt($s, $i + 1) === 0x20
                    || JavaString::charAt($s, $i + 1) === 0x09)) {
                throw new QuartzParseError("'/' must be followed by an integer.");
            }
            if ($ch === ord('*')) {
                $i++;
            }
            $ch = JavaString::charAt($s, $i);
            if ($ch === ord('/')) {
                $i++;
                if ($i >= $len) {
                    throw new QuartzParseError('Unexpected end of string.');
                }
                // 「*/」之后到结尾按 Integer#parseInt 取值（Quartz 的 findNextWhiteSpace 条件恒真，总是取到结尾）
                $incr = JavaString::parseInt(JavaString::substring($s, $i, $len));
                $i++;
                if ($incr > 10) {
                    $i++;
                }
                self::checkIncrementRange($incr, $type);
            } else {
                $incr = 1;
            }
            $this->addToSet(self::ALL_SPEC_INT, -1, $incr, $type);

            return $i;
        }
        if ($ch === ord('L')) {
            if ($type < self::DAY_OF_MONTH) {
                throw new QuartzParseError("'L' not expected in seconds, minutes or hours fields.");
            }
            $i++;
            if ($type === self::DAY_OF_WEEK) {
                $this->addToSet(7, 7, 0, $type);
            }
            if ($type === self::DAY_OF_MONTH) {
                $dom = self::LAST_DAY_OFFSET_END;
                $nearestWeekday = false;
                if ($len > $i) {
                    $ch = JavaString::charAt($s, $i);
                    if ($ch === ord('-')) {
                        [$value, $next] = self::getValue(0, $s, $i + 1);
                        if ($value > self::MAX_LAST_DAY_OFFSET) {
                            throw new QuartzParseError('Offset from last day must be <= ' . self::MAX_LAST_DAY_OFFSET);
                        }
                        $dom -= $value;
                        $i = $next;
                    }
                    if ($len > $i) {
                        $ch = JavaString::charAt($s, $i);
                        if ($ch === ord('W')) {
                            $nearestWeekday = true;
                            $i++;
                        }
                    }
                }
                $this->expand(1);
                if ($nearestWeekday) {
                    $this->nearestWeekdays->add($dom);
                } else {
                    $this->daysOfMonth->add($dom);
                }
            }

            return $i;
        }
        if ($ch >= ord('0') && $ch <= ord('9')) {
            $val = JavaString::parseInt([$ch]);
            $i++;
            if ($i >= $len) {
                $this->addToSet($val, -1, -1, $type);
            } else {
                $ch = JavaString::charAt($s, $i);
                if ($ch >= ord('0') && $ch <= ord('9')) {
                    [$val, $i] = self::getValue($val, $s, $i);
                }

                return $this->checkNext($i, $s, $val, $type);
            }
        } else {
            throw new QuartzParseError('Unexpected character');
        }

        return $i;
    }

    /**
     * 「#」之后到结尾按 Integer#parseInt 取第几个，必须在 1 到 5 之间。
     *
     * @param list<int> $s
     *
     * @throws QuartzParseError
     */
    private static function parseNth(array $s, int $i): int
    {
        try {
            $nth = JavaString::parseInt(JavaString::substring($s, $i, count($s)));
        } catch (JavaRuntimeError) {
            throw new QuartzParseError("A numeric value between 1 and 5 must follow the '#' option");
        }
        if ($nth < 1 || $nth > 5) {
            throw new QuartzParseError("A numeric value between 1 and 5 must follow the '#' option");
        }

        return $nth;
    }

    /**
     * @throws QuartzParseError
     */
    private static function checkIncrementRange(int $incr, int $type): void
    {
        if ($incr > 59 && ($type === self::SECOND || $type === self::MINUTE)) {
            throw new QuartzParseError('Increment >= 60');
        }
        if ($incr > 23 && $type === self::HOUR) {
            throw new QuartzParseError('Increment >= 24');
        }
        if ($incr > 31 && $type === self::DAY_OF_MONTH) {
            throw new QuartzParseError('Increment >= 31');
        }
        if ($incr > 7 && $type === self::DAY_OF_WEEK) {
            throw new QuartzParseError('Increment >= 7');
        }
        if ($incr > 12 && $type === self::MONTH) {
            throw new QuartzParseError('Increment >= 12');
        }
    }

    /**
     * @param list<int> $s
     *
     * @throws QuartzParseError|JavaRuntimeError
     */
    private function checkNext(int $pos, array $s, int $val, int $type): int
    {
        $end = -1;
        $i = $pos;
        $len = count($s);
        if ($i >= $len) {
            $this->addToSet($val, $end, -1, $type);

            return $i;
        }
        $ch = JavaString::charAt($s, $pos);
        switch ($ch) {
            case ord('L'):
                if ($type !== self::DAY_OF_WEEK) {
                    throw new QuartzParseError("'L' option is not valid here.");
                }
                if ($val < 1 || $val > 7) {
                    throw new QuartzParseError('Day-of-Week values must be between 1 and 7');
                }
                $this->lastDayOfWeek = true;
                $this->expand(1);
                $this->set($type)->add($val);

                return $i + 1;
            case ord('W'):
                if ($type !== self::DAY_OF_MONTH) {
                    throw new QuartzParseError("'W' option is not valid here.");
                }
                if ($val > 31) {
                    throw new QuartzParseError("The 'W' option does not make sense with values larger than 31 (max number of days in a month)");
                }
                $this->expand(1);
                $this->nearestWeekdays->add($val);

                return $i + 1;
            case ord('#'):
                if ($type !== self::DAY_OF_WEEK) {
                    throw new QuartzParseError("'#' option is not valid here.");
                }
                $i++;
                $this->nthDayOfWeek = self::parseNth($s, $i);
                $this->expand(1);
                $this->set($type)->add($val);

                return $i + 1;
            case ord('-'):
                $i++;
                $ch = JavaString::charAt($s, $i);
                $v = JavaString::parseInt([$ch]);
                $end = $v;
                $i++;
                if ($i >= $len) {
                    $this->addToSet($val, $end, 1, $type);

                    return $i;
                }
                $ch = JavaString::charAt($s, $i);
                if ($ch >= ord('0') && $ch <= ord('9')) {
                    [$end, $i] = self::getValue($v, $s, $i);
                }
                if ($i < $len && JavaString::charAt($s, $i) === ord('/')) {
                    $i++;
                    $ch = JavaString::charAt($s, $i);
                    $v2 = JavaString::parseInt([$ch]);
                    $i++;
                    if ($i >= $len) {
                        $this->addToSet($val, $end, $v2, $type);

                        return $i;
                    }
                    $ch = JavaString::charAt($s, $i);
                    if ($ch >= ord('0') && $ch <= ord('9')) {
                        [$v3, $next] = self::getValue($v2, $s, $i);
                        $this->addToSet($val, $end, $v3, $type);

                        return $next;
                    }
                    $this->addToSet($val, $end, $v2, $type);

                    return $i;
                }
                $this->addToSet($val, $end, 1, $type);

                return $i;
            case ord('/'):
                if ($i + 1 >= $len || JavaString::charAt($s, $i + 1) === 0x20 || JavaString::charAt($s, $i + 1) === 0x09) {
                    throw new QuartzParseError("'/' must be followed by an integer.");
                }
                $i++;
                $ch = JavaString::charAt($s, $i);
                $v2 = JavaString::parseInt([$ch]);
                $i++;
                if ($i >= $len) {
                    self::checkIncrementRange($v2, $type);
                    $this->addToSet($val, $end, $v2, $type);

                    return $i;
                }
                $ch = JavaString::charAt($s, $i);
                if ($ch >= ord('0') && $ch <= ord('9')) {
                    [$v3, $next] = self::getValue($v2, $s, $i);
                    self::checkIncrementRange($v3, $type);
                    $this->addToSet($val, $end, $v3, $type);

                    return $next;
                }
                throw new QuartzParseError("Unexpected character after '/'");
        }
        $this->addToSet($val, $end, 0, $type);

        return $i + 1;
    }

    /**
     * @throws QuartzParseError|JavaRuntimeError
     */
    private function addToSet(int $val, int $end, int $incr, int $type): void
    {
        $set = $this->set($type);
        switch ($type) {
            case self::SECOND:
            case self::MINUTE:
                if (($val < 0 || $val > 59 || $end > 59) && $val !== self::ALL_SPEC_INT) {
                    throw new QuartzParseError('Minute and Second values must be between 0 and 59');
                }
                break;
            case self::HOUR:
                if (($val < 0 || $val > 23 || $end > 23) && $val !== self::ALL_SPEC_INT) {
                    throw new QuartzParseError('Hour values must be between 0 and 23');
                }
                break;
            case self::DAY_OF_MONTH:
                if (($val < 1 || $val > 31 || $end > 31) && $val !== self::ALL_SPEC_INT && $val !== self::NO_SPEC_INT) {
                    throw new QuartzParseError('Day of month values must be between 1 and 31');
                }
                break;
            case self::MONTH:
                if (($val < 1 || $val > 12 || $end > 12) && $val !== self::ALL_SPEC_INT) {
                    throw new QuartzParseError('Month values must be between 1 and 12');
                }
                break;
            case self::DAY_OF_WEEK:
                if (($val === 0 || $val > 7 || $end > 7) && $val !== self::ALL_SPEC_INT && $val !== self::NO_SPEC_INT) {
                    throw new QuartzParseError('Day-of-Week values must be between 1 and 7');
                }
                break;
        }

        if (($incr === 0 || $incr === -1) && $val !== self::ALL_SPEC_INT) {
            $this->expand(1);
            if ($type === self::YEAR && $val > self::MAX_RELEVANT_YEAR) {
                $set->add(self::YEAR_BEYOND); // 单个年份同样记为哨兵（见 MAX_RELEVANT_YEAR）
            } elseif ($val !== -1) {
                $set->add($val);
            } else {
                $set->add(self::NO_SPEC_INT);
            }

            return;
        }

        $startAt = $val;
        $stopAt = $end;
        if ($val === self::ALL_SPEC_INT && $incr <= 0) {
            $incr = 1;
            $set->add(self::ALL_SPEC_INT); // 标记，同时照常填值
        }
        [$stopAt, $startAt] = match ($type) {
            self::SECOND, self::MINUTE => self::defaultRange($stopAt, $startAt, 59, 0),
            self::HOUR => self::defaultRange($stopAt, $startAt, 23, 0),
            self::DAY_OF_MONTH => self::defaultRange($stopAt, $startAt, 31, 1),
            self::MONTH => self::defaultRange($stopAt, $startAt, 12, 1),
            self::DAY_OF_WEEK => self::defaultRange($stopAt, $startAt, 7, 1),
            default => self::defaultRange($stopAt, $startAt, $this->maxYear, 1970),
        };

        // 范围的终点小于起点时跨界：加上该字段的最大值，再取模
        $maxValue = -1;
        if ($stopAt < $startAt) {
            $maxValue = match ($type) {
                self::SECOND, self::MINUTE => 60,
                self::HOUR => 24,
                self::MONTH => 12,
                self::DAY_OF_WEEK => 7,
                self::DAY_OF_MONTH => 31,
                default => throw new JavaRuntimeError('IllegalArgumentException'), // Start year must be less than stop year
            };
            $stopAt = self::int32($stopAt + $maxValue);
        }
        // int 运算：步长很大时与 Java 一样溢出回绕。年份字段的取值范围不受校验（Quartz 只校验其它字段），这里按
        // expandYear 有界展开。每轮按 Java 这段循环的迭代次数计入全表达式的预算。
        for ($i = $startAt; $i <= $stopAt;) {
            if ($type === self::YEAR) {
                [$next, $done, $n] = $this->expandYear($i, $stopAt, $incr);
                $this->expand($n);
                if ($done) {
                    return;
                }
                $i = $next;
                continue;
            }
            $this->expand(1);
            if ($maxValue === -1) {
                $set->add($i);
            } else {
                $i2 = $i % $maxValue;
                if ($i2 === 0 && ($type === self::MONTH || $type === self::DAY_OF_WEEK || $type === self::DAY_OF_MONTH)) {
                    $i2 = $maxValue;
                }
                $set->add($i2);
            }
            $i = self::int32($i + $incr);
        }
    }

    /**
     * 计入展开的迭代次数，超过 MAX_EXPAND_STEPS 时按表达式不正确拒绝。
     *
     * @throws QuartzParseError
     */
    private function expand(int $n): void
    {
        $this->expandSteps += $n;
        if ($this->expandSteps > self::MAX_EXPAND_STEPS) {
            throw new QuartzParseError('Expression expands too many values');
        }
    }

    /**
     * 年份字段展开循环的一段，与 Java 的 `for (i = startAt; i <= stopAt; i += incr)` 结果等价：1..2999 的取值照常加入；
     * 大于 2999 的一段记为哨兵，直接跳到这一段最后一个不大于 stopAt 的值再加步长（回绕或结束）；不大于 0 的一段整段
     * 跳过。返回下一轮的 i、是否结束、这一段相当于 Java 的迭代次数。
     *
     * @return array{int, bool, int}
     */
    private function expandYear(int $i, int $stopAt, int $incr): array
    {
        if ($i <= 0) {
            // 跳到第一个不小于 1 的值：i + k*incr ≤ incr，不会溢出
            $k = intdiv(1 - $i + $incr - 1, $incr);

            return [$i + $k * $incr, false, $k];
        }
        if ($i > self::MAX_RELEVANT_YEAR) {
            $this->years->add(self::YEAR_BEYOND);
            $k = intdiv($stopAt - $i, $incr);
            $after = $i + ($k + 1) * $incr;
            if ($after > 2147483647) {
                return [self::int32($after), false, $k + 1]; // int 溢出回绕为负数，Java 继续循环
            }

            return [0, true, $k + 1];
        }
        $this->years->add($i);

        return [self::int32($i + $incr), false, 1];
    }

    /**
     * @return array{int, int}
     */
    private static function defaultRange(int $stopAt, int $startAt, int $stopDefault, int $startDefault): array
    {
        if ($stopAt === -1) {
            $stopAt = $stopDefault;
        }
        if ($startAt === -1 || $startAt === self::ALL_SPEC_INT) {
            $startAt = $startDefault;
        }

        return [$stopAt, $startAt];
    }

    /**
     * 从 i 起读连续的 ASCII 数字，拼在 v 之后按 Integer#parseInt 取值；返回值与之后的位置（读到结尾时位置为长度加一，
     * 同 Quartz）。
     *
     * @param list<int> $s
     *
     * @return array{int, int}
     *
     * @throws JavaRuntimeError
     */
    private static function getValue(int $v, array $s, int $i): array
    {
        $len = count($s);
        $ch = JavaString::charAt($s, $i);
        $digits = array_map(ord(...), str_split((string) $v));
        while ($ch >= 0x30 && $ch <= 0x39) {
            $digits[] = $ch;
            $i++;
            if ($i >= $len) {
                break;
            }
            $ch = JavaString::charAt($s, $i);
        }

        return [JavaString::parseInt($digits), $i >= $len ? $i + 1 : $i];
    }

    /** Java int 运算的溢出回绕。 */
    private static function int32(int $v): int
    {
        return (($v + 0x80000000) & 0xFFFFFFFF) - 0x80000000;
    }

    // ========== 下一次触发时间（cron_next.go） ==========

    /**
     * CronExpression#getTimeAfter 的逐行移植。
     *
     * @throws JavaRuntimeError
     */
    private function timeAfter(int $afterMillis, \DateTimeZone $zone): ?int
    {
        $cl = new JavaCalendar($zone, 0);
        // 向后移一秒，计算的是「之后」的时刻；不处理毫秒
        $afterMillis += 1000;
        $cl->setTimeInMillis($afterMillis);
        $cl->set(JavaCalendar::MILLISECOND, 0);

        while (true) {
            if ($cl->get(JavaCalendar::YEAR) > 2999) { // 防止死循环
                return null;
            }

            $sec = $cl->get(JavaCalendar::SECOND);
            $minute = $cl->get(JavaCalendar::MINUTE);

            // 秒
            $v = $this->seconds->ceiling($sec);
            if ($v !== null) {
                $sec = $v;
            } else {
                $sec = $this->seconds->first();
                $minute++;
                $cl->set(JavaCalendar::MINUTE, $minute);
            }
            $cl->set(JavaCalendar::SECOND, $sec);

            $minute = $cl->get(JavaCalendar::MINUTE);
            $hr = $cl->get(JavaCalendar::HOUR_OF_DAY);
            $t = -1;

            // 分
            $v = $this->minutes->ceiling($minute);
            if ($v !== null) {
                $t = $minute;
                $minute = $v;
            } else {
                $minute = $this->minutes->first();
                $hr++;
            }
            if ($minute !== $t) {
                $cl->set(JavaCalendar::SECOND, 0);
                $cl->set(JavaCalendar::MINUTE, $minute);
                self::setCalendarHour($cl, $hr);
                continue;
            }
            $cl->set(JavaCalendar::MINUTE, $minute);

            $hr = $cl->get(JavaCalendar::HOUR_OF_DAY);
            $day = $cl->get(JavaCalendar::DAY_OF_MONTH);
            $t = -1;

            // 时
            $v = $this->hours->ceiling($hr);
            if ($v !== null) {
                $t = $hr;
                $hr = $v;
            } else {
                $hr = $this->hours->first();
                $day++;
            }
            if ($hr !== $t) {
                $cl->set(JavaCalendar::SECOND, 0);
                $cl->set(JavaCalendar::MINUTE, 0);
                $cl->set(JavaCalendar::DAY_OF_MONTH, $day);
                self::setCalendarHour($cl, $hr);
                continue;
            }
            $cl->set(JavaCalendar::HOUR_OF_DAY, $hr);

            $day = $cl->get(JavaCalendar::DAY_OF_MONTH);
            $mon = $cl->get(JavaCalendar::MONTH) + 1;
            $t = -1;
            $tmon = $mon;

            // 日
            $dayOfMSpec = !$this->daysOfMonth->contains(self::NO_SPEC_INT);
            $dayOfWSpec = !$this->daysOfWeek->contains(self::NO_SPEC_INT);
            if ($dayOfMSpec && !$dayOfWSpec) { // 按每月第几天
                $year = $cl->get(JavaCalendar::YEAR);
                $smallestDay = $this->findSmallestDay($day, $mon, $year, $this->daysOfMonth);
                $weekdayDay = $this->findSmallestDay($day, $mon, $year, $this->nearestWeekdays);
                $t = $day;
                $day = -1;
                if ($weekdayDay !== null) {
                    $day = $weekdayDay;
                    // 计算「W」时 Quartz 用 Calendar.getInstance() 取当前时刻，未清零的毫秒参与比较
                    $tcal = new JavaCalendar($zone, (int) floor(microtime(true) * 1000));
                    $tcal->set(JavaCalendar::SECOND, 0);
                    $tcal->set(JavaCalendar::MINUTE, 0);
                    $tcal->set(JavaCalendar::HOUR_OF_DAY, 0);
                    $tcal->set(JavaCalendar::DAY_OF_MONTH, $day);
                    $tcal->set(JavaCalendar::MONTH, $mon - 1);
                    $tcal->set(JavaCalendar::YEAR, $cl->get(JavaCalendar::YEAR));

                    $ldom = self::lastDayOfMonth($mon, $cl->get(JavaCalendar::YEAR));
                    $dow = $tcal->get(JavaCalendar::DAY_OF_WEEK);
                    if ($dow === 7 && $day === 1) { // 周六且是 1 号
                        $day += 2;
                    } elseif ($dow === 7) {
                        $day--;
                    } elseif ($dow === 1 && $day === $ldom) { // 周日且是月末
                        $day -= 2;
                    } elseif ($dow === 1) {
                        $day++;
                    }

                    $tcal->set(JavaCalendar::SECOND, $sec);
                    $tcal->set(JavaCalendar::MINUTE, $minute);
                    $tcal->set(JavaCalendar::HOUR_OF_DAY, $hr);
                    $tcal->set(JavaCalendar::DAY_OF_MONTH, $day);
                    $tcal->set(JavaCalendar::MONTH, $mon - 1);
                    if ($tcal->getTimeInMillis() < $afterMillis) {
                        $day = -1;
                    }
                }

                $needAdvance = false;
                if ($smallestDay !== null) {
                    if ($day === -1 || $smallestDay < $day) {
                        $day = $smallestDay;
                        $needAdvance = true;
                    }
                } elseif ($day === -1) {
                    $day = 1;
                    $mon++;
                    $needAdvance = true;
                }
                if ($needAdvance && ($day !== $t || $mon !== $tmon)) {
                    $cl->set(JavaCalendar::SECOND, 0);
                    $cl->set(JavaCalendar::MINUTE, 0);
                    $cl->set(JavaCalendar::HOUR_OF_DAY, 0);
                    $cl->set(JavaCalendar::DAY_OF_MONTH, $day);
                    $cl->set(JavaCalendar::MONTH, $mon - 1);
                    continue;
                }
            } elseif ($dayOfWSpec && !$dayOfMSpec) { // 按星期
                if ($this->lastDayOfWeek) { // 本月最后一个星期几
                    $dow = $this->daysOfWeek->first();
                    $cDow = $cl->get(JavaCalendar::DAY_OF_WEEK);
                    $daysToAdd = 0;
                    if ($cDow < $dow) {
                        $daysToAdd = self::int32($dow - $cDow);
                    }
                    if ($cDow > $dow) {
                        $daysToAdd = self::int32($dow + (7 - $cDow));
                    }
                    $lDay = self::lastDayOfMonth($mon, $cl->get(JavaCalendar::YEAR));
                    if (self::int32($day + $daysToAdd) > $lDay) { // 本月的已经错过
                        $cl->set(JavaCalendar::SECOND, 0);
                        $cl->set(JavaCalendar::MINUTE, 0);
                        $cl->set(JavaCalendar::HOUR_OF_DAY, 0);
                        $cl->set(JavaCalendar::DAY_OF_MONTH, 1);
                        $cl->set(JavaCalendar::MONTH, $mon);
                        continue;
                    }
                    // for (day + daysToAdd + 7 <= lDay) daysToAdd += 7，按 int 运算一次算出
                    $x = self::int32($day + $daysToAdd);
                    if (self::int32($x + 7) <= $lDay) {
                        $daysToAdd = self::int32($daysToAdd + 7 * (intdiv($lDay - 7 - $x, 7) + 1));
                    }
                    $day = self::int32($day + $daysToAdd);
                    if ($daysToAdd > 0) {
                        $cl->set(JavaCalendar::SECOND, 0);
                        $cl->set(JavaCalendar::MINUTE, 0);
                        $cl->set(JavaCalendar::HOUR_OF_DAY, 0);
                        $cl->set(JavaCalendar::DAY_OF_MONTH, $day);
                        $cl->set(JavaCalendar::MONTH, $mon - 1);
                        continue;
                    }
                } elseif ($this->nthDayOfWeek !== 0) { // 本月第 N 个星期几
                    $dow = $this->daysOfWeek->first();
                    $cDow = $cl->get(JavaCalendar::DAY_OF_WEEK);
                    $daysToAdd = 0;
                    if ($cDow < $dow) {
                        $daysToAdd = self::int32($dow - $cDow);
                    } elseif ($cDow > $dow) {
                        $daysToAdd = self::int32($dow + (7 - $cDow));
                    }
                    $dayShifted = $daysToAdd > 0;
                    $day = self::int32($day + $daysToAdd);
                    $weekOfMonth = intdiv($day, 7);
                    if ($day % 7 > 0) {
                        $weekOfMonth++;
                    }
                    $daysToAdd = self::int32(self::int32($this->nthDayOfWeek - $weekOfMonth) * 7);
                    $day = self::int32($day + $daysToAdd);
                    if ($daysToAdd < 0 || $day > self::lastDayOfMonth($mon, $cl->get(JavaCalendar::YEAR))) {
                        $cl->set(JavaCalendar::SECOND, 0);
                        $cl->set(JavaCalendar::MINUTE, 0);
                        $cl->set(JavaCalendar::HOUR_OF_DAY, 0);
                        $cl->set(JavaCalendar::DAY_OF_MONTH, 1);
                        $cl->set(JavaCalendar::MONTH, $mon);
                        continue;
                    }
                    if ($daysToAdd > 0 || $dayShifted) {
                        $cl->set(JavaCalendar::SECOND, 0);
                        $cl->set(JavaCalendar::MINUTE, 0);
                        $cl->set(JavaCalendar::HOUR_OF_DAY, 0);
                        $cl->set(JavaCalendar::DAY_OF_MONTH, $day);
                        $cl->set(JavaCalendar::MONTH, $mon - 1);
                        continue;
                    }
                } else {
                    $cDow = $cl->get(JavaCalendar::DAY_OF_WEEK);
                    $dow = $this->daysOfWeek->ceiling($cDow) ?? $this->daysOfWeek->first();
                    $daysToAdd = 0;
                    if ($cDow < $dow) {
                        $daysToAdd = self::int32($dow - $cDow);
                    }
                    if ($cDow > $dow) {
                        $daysToAdd = self::int32($dow + (7 - $cDow));
                    }
                    $lDay = self::lastDayOfMonth($mon, $cl->get(JavaCalendar::YEAR));
                    if (self::int32($day + $daysToAdd) > $lDay) { // 会越过月末
                        $cl->set(JavaCalendar::SECOND, 0);
                        $cl->set(JavaCalendar::MINUTE, 0);
                        $cl->set(JavaCalendar::HOUR_OF_DAY, 0);
                        $cl->set(JavaCalendar::DAY_OF_MONTH, 1);
                        $cl->set(JavaCalendar::MONTH, $mon);
                        continue;
                    }
                    if ($daysToAdd > 0) {
                        $cl->set(JavaCalendar::SECOND, 0);
                        $cl->set(JavaCalendar::MINUTE, 0);
                        $cl->set(JavaCalendar::HOUR_OF_DAY, 0);
                        $cl->set(JavaCalendar::DAY_OF_MONTH, self::int32($day + $daysToAdd));
                        $cl->set(JavaCalendar::MONTH, $mon - 1);
                        continue;
                    }
                }
            } else {
                throw new JavaRuntimeError('UnsupportedOperationException');
            }
            $cl->set(JavaCalendar::DAY_OF_MONTH, $day);

            $mon = $cl->get(JavaCalendar::MONTH) + 1;
            $year = $cl->get(JavaCalendar::YEAR);
            $t = -1;

            // 表达式永远不会触发时，到这里结束
            if ($year > $this->maxYear) {
                return null;
            }

            // 月
            $v = $this->months->ceiling($mon);
            if ($v !== null) {
                $t = $mon;
                $mon = $v;
            } else {
                $mon = $this->months->first();
                $year++;
            }
            if ($mon !== $t) {
                $cl->set(JavaCalendar::SECOND, 0);
                $cl->set(JavaCalendar::MINUTE, 0);
                $cl->set(JavaCalendar::HOUR_OF_DAY, 0);
                $cl->set(JavaCalendar::DAY_OF_MONTH, 1);
                $cl->set(JavaCalendar::MONTH, self::int32($mon - 1));
                $cl->set(JavaCalendar::YEAR, $year);
                continue;
            }
            $cl->set(JavaCalendar::MONTH, $mon - 1);

            $year = $cl->get(JavaCalendar::YEAR);
            $t = -1;

            // 年
            $v = $this->years->ceiling($year);
            if ($v === null) {
                return null; // 没有更多年份
            }
            $t = $year;
            $year = $v;
            if ($year !== $t) {
                $cl->set(JavaCalendar::SECOND, 0);
                $cl->set(JavaCalendar::MINUTE, 0);
                $cl->set(JavaCalendar::HOUR_OF_DAY, 0);
                $cl->set(JavaCalendar::DAY_OF_MONTH, 1);
                $cl->set(JavaCalendar::MONTH, 0);
                $cl->set(JavaCalendar::YEAR, $year);
                continue;
            }
            $cl->set(JavaCalendar::YEAR, $year);

            return $cl->getTimeInMillis();
        }
    }

    /** 设置小时；夏令时跳过该小时时改设下一小时。 */
    private static function setCalendarHour(JavaCalendar $cl, int $hour): void
    {
        $cl->set(JavaCalendar::HOUR_OF_DAY, $hour);
        if ($cl->get(JavaCalendar::HOUR_OF_DAY) !== $hour && $hour !== 24) {
            $cl->set(JavaCalendar::HOUR_OF_DAY, $hour + 1);
        }
    }

    /**
     * @throws JavaRuntimeError
     */
    private static function lastDayOfMonth(int $month, int $year): int
    {
        return match ($month) {
            1, 3, 5, 7, 8, 10, 12 => 31,
            2 => ($year % 4 === 0 && $year % 100 !== 0) || $year % 400 === 0 ? 29 : 28,
            4, 6, 9, 11 => 30,
            default => throw new JavaRuntimeError('IllegalArgumentException'), // Illegal month number
        };
    }

    /**
     * 本月 day 及之后最近的一天，没有时为 null：「L」「L-n」存为 LAST_DAY_OFFSET_END 减偏移，与普通日期比较时用
     * Quartz 原样的换算（含它的比较方式）。
     *
     * @throws JavaRuntimeError
     */
    private function findSmallestDay(int $day, int $mon, int $year, SortedIntSet $set): ?int
    {
        if ($set->isEmpty()) {
            return null;
        }
        $lastDay = self::lastDayOfMonth($mon, $year);
        $smallestDay = 2147483647;
        $d = $set->ceiling(self::LAST_DAY_OFFSET_END - ($lastDay - $day));
        if ($d !== null) {
            $smallestDay = $d - self::LAST_DAY_OFFSET_START + 1;
        }
        $first = $set->ceiling($day);
        if ($first !== null && $first < self::LAST_DAY_OFFSET_START && $first < $smallestDay && $first <= $lastDay) {
            return $first;
        }
        if ($smallestDay === 2147483647) {
            return null;
        }

        return $smallestDay + $lastDay - self::LAST_DAY_OFFSET_START + 1;
    }
}
