<?php

declare(strict_types=1);

namespace tests\Unit\framework\job;

use app\framework\job\quartz\CronComputeException;
use app\framework\job\quartz\CronExpression;
use app\framework\job\quartz\InvalidCronException;
use PHPUnit\Framework\TestCase;

/**
 * Quartz 2.5.2 CronExpression 移植的差分与边界测试（同 Go go/internal/framework/job/cron_test.go 与同一份语料）。
 *
 * quartz_probe.tsv.gz 复制自 go/internal/framework/job/testdata：Quartz 2.5.2 在 JDK 17.0.17 上实跑的 9740 条（类加载在
 * 2026 年，MAX_YEAR 为 2126）。每行为「编号 TAB 时区 TAB 起点毫秒 TAB 表达式原文十六进制 TAB 结果」，结果为 INVALID，
 * 或从起点起连续 5 次触发的毫秒（没有更多时以 END 结尾、计算抛异常时以 EXC 结尾）。编号首字母分组：f 为 go-quartz
 * 对照的原 4000 条，d 夏令时 1500 条、r 字符级随机 4000 条、m 毫秒起点 240 条。生成器在
 * output/family-six-system-infra.PUzvG2/go/cron-probe。year_bound_probe.tsv 为年份与溢出边界的 210 条（格式相同，未压缩）。
 */
final class CronExpressionTest extends TestCase
{
    private const CORPUS = __DIR__ . '/../../../fixtures/framework/job/quartz_probe.tsv.gz';
    private const CORPUS_SHA256 = 'f805da25b1358f79c4822494f7fc25b99bff06b4d3e7f3d392839b32c14aefbf';
    private const YEAR_BOUND = __DIR__ . '/../../../fixtures/framework/job/year_bound_probe.tsv';
    /** 固定 Java 实跑时的 MAX_YEAR（类加载年份 2026 加 100） */
    private const JAVA_MAX_YEAR = 2126;

    /**
     * 逐条对照 Quartz 实跑结果：是否有效，以及从起点起连续 5 次触发。只有 Africa/Casablanca 在 PHP 自带时区库与
     * JDK 17.0.17 的 tzdata 不同时跳过（同 Go：该时区只出现在夏令时组，跳过不超过 200 条），其余必须全部一致。
     */
    public function testMatchesQuartz(): void
    {
        self::assertSame(self::CORPUS_SHA256, hash_file('sha256', self::CORPUS));
        $lines = gzfile(self::CORPUS);
        self::assertIsArray($lines);
        $zones = [];
        $total = $valid = $skipped = 0;
        $failures = [];
        $groupTotal = $groupRun = [];
        foreach ($lines as $line) {
            $fields = explode("\t", rtrim($line, "\n"));
            [$id, $zone, $start, $hex] = $fields;
            $want = implode("\t", array_slice($fields, 4));
            $total++;
            $group = $id[0];
            $groupTotal[$group] = ($groupTotal[$group] ?? 0) + 1;
            $tz = $zones[$zone] ??= new \DateTimeZone($zone);
            if (!self::tzdataMatchesJdk($tz)) {
                $skipped++;
                continue;
            }
            $groupRun[$group] = ($groupRun[$group] ?? 0) + 1;
            $raw = (string) hex2bin($hex);
            $got = self::probe($raw, (int) $start, $tz);
            if ($want !== 'INVALID') {
                $valid++;
            }
            if ($got !== $want) {
                $failures[] = sprintf(
                    '%s %s %s 起点 %s：期望 %s，实际 %s',
                    $id,
                    $zone,
                    json_encode($raw, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE),
                    $start,
                    $want,
                    $got,
                );
            }
        }
        self::assertSame(9740, $total, '样本数');
        self::assertSame([], array_slice($failures, 0, 20), count($failures) . '/' . ($total - $skipped) . ' 条与 Quartz 不一致');
        self::assertLessThanOrEqual(200, $skipped, '只有 Africa/Casablanca 可能因时区库版本跳过');
        self::assertSame(4000, $groupRun['f'] ?? 0, '原 4000 条必须全部执行');
        foreach (['r', 'm'] as $group) {
            self::assertSame($groupTotal[$group], $groupRun[$group] ?? 0, "扩展组 {$group} 不应跳过");
        }
        fwrite(STDERR, sprintf(
            "\n[Quartz 差分] %d 条一致（有效 %d 条），跳过 Africa/Casablanca %d 条（PHP 时区库 %s 与 JDK 17.0.17 不同）\n",
            $total - $skipped,
            $valid,
            $skipped,
            timezone_version_get(),
        ));
    }

    /** 年份与日历边界的 210 条（35 个表达式 × 3 个起点 × 2 个时区），由 Quartz 在独立 JVM 实跑，逐条一致。 */
    public function testYearBoundMatchesQuartz(): void
    {
        $lines = file(self::YEAR_BOUND, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        self::assertCount(210, $lines);
        $failures = [];
        foreach ($lines as $line) {
            $fields = explode("\t", $line);
            $raw = (string) hex2bin($fields[3]);
            $want = implode("\t", array_slice($fields, 4));
            $started = hrtime(true);
            $got = self::probe($raw, (int) $fields[2], new \DateTimeZone($fields[1]));
            self::assertLessThan(2_000_000_000, hrtime(true) - $started, "{$fields[0]} 超过 2 秒");
            if ($got !== $want) {
                $failures[] = "{$fields[0]} {$fields[1]} {$raw} 起点 {$fields[2]}：期望 {$want}，实际 {$got}";
            }
        }
        self::assertSame([], $failures);
    }

    /**
     * 没有 Java 结果可比的纯逻辑部分（同 Go TestCronYearExpansionIsBounded）：Java 展开年份时耗尽内存或回绕不终止的
     * 表达式按不正确拒绝；整个表达式合计超过 2^20 次同样拒绝，恰好 2^20 次照常解析；超过 2999 的年份记为哨兵。
     */
    public function testYearExpansionIsBounded(): void
    {
        foreach (['0 0 0 1 1 ? 1970-2147483647', '0 0 0 1 1 ? 2147483640-2147483647', '0 0 0 1 1 ? 3001-2147483646',
            '0 0 0 1 1 ? 0-2147483647/2', '0 0 0 1 1 ? 1970-2147483646/7', '0 0 0 1 1 ? 2147483000-2147483647/1000'] as $expression) {
            self::assertFalse(self::validWithin($expression, 1.0), $expression);
        }
        $years = static fn(int $n): string => rtrim(str_repeat('1970-2999,', $n), ','); // 每段 1030 次
        $repeat = static fn(string $token, int $n): string => rtrim(str_repeat($token . ',', $n), ',');
        foreach ([
            '年份 1100 段' => '0 0 0 1 1 ? ' . $years(1100),
            '秒 310 段加年份 1000 段' => $repeat('0-59', 310) . ' 0 0 1 1 ? ' . $years(1000),
            'LW 21 个加年份 1018 段' => '0 0 0 ' . $repeat('LW', 21) . ' * ? ' . $years(1018),
        ] as $label => $expression) {
            self::assertFalse(self::validWithin($expression, 20.0), $label);
        }
        $cron = CronExpression::parse('0 0 0 1 1 ? ' . $years(1000), self::JAVA_MAX_YEAR);
        self::assertCount(1030, $cron->getYears());
        self::assertLessThanOrEqual(CronExpression::MAX_EXPAND_STEPS, $cron->getExpandSteps());
        $cron = CronExpression::parse('0 0 0 ' . $repeat('LW', 20) . ' * ? ' . $years(1018), self::JAVA_MAX_YEAR);
        self::assertSame(CronExpression::MAX_EXPAND_STEPS, $cron->getExpandSteps(), '恰好 2^20 次应照常解析');

        $start = (new \DateTimeImmutable('2026-12-07T00:00:00Z'))->getTimestamp() * 1000;
        // 2999 也大于 MAX_YEAR（2126），getTimeAfter 到那一年即返回 null：只有 2100 触发一次
        $once2100 = (new \DateTimeImmutable('2100-01-01T00:00:00Z'))->getTimestamp() * 1000 . "\tEND";
        foreach (['0 0 0 1 1 ? 2147483646' => 'END', '0 0 0 1 1 ? 3000-3005,2147483000' => 'END',
            '0 0 0 1 1 ? 2100,2999-3001' => $once2100] as $expression => $want) {
            $years = CronExpression::parse($expression, self::JAVA_MAX_YEAR)->getYears();
            self::assertSame(CronExpression::YEAR_BEYOND, end($years), $expression);
            self::assertSame($want, self::probe($expression, $start, new \DateTimeZone('UTC')), $expression);
        }
    }

    /** 「L」「W」「#」等日历取值不经 addToSet，同样每个计入展开预算，与普通的单个取值相同。 */
    public function testBudgetCoversCalendarBranches(): void
    {
        $steps = static fn(string $expression): int => CronExpression::parse($expression)->getExpandSteps();
        foreach (['L', 'L-3', 'LW', 'L-3W', '15W'] as $token) {
            self::assertSame($steps('0 0 0 1 * ?'), $steps("0 0 0 {$token} * ?"), "日 {$token}");
            self::assertSame($steps('0 0 0 1,1 * ?'), $steps("0 0 0 {$token},{$token} * ?"), "日 {$token} 两个");
        }
        foreach (['5L', '5#2', 'L', 'FRIL', 'MON#2'] as $token) {
            self::assertSame($steps('0 0 0 ? * 5'), $steps("0 0 0 ? * {$token}"), "星期 {$token}");
        }
    }

    /** 超过 64 KiB 的表达式不分词、按不正确拒绝；恰好等于上限的照常解析。 */
    public function testLengthIsBounded(): void
    {
        $base = '0 0 0 * * ?';
        $padded = $base . str_repeat(' ', CronExpression::MAX_EXPRESSION_LENGTH - strlen($base));
        self::assertTrue(CronExpression::isValid($padded));
        self::assertFalse(CronExpression::isValid($padded . ' '));
    }

    public function testQuirks(): void
    {
        $shanghai = new \DateTimeZone('Asia/Shanghai');
        $start = new \DateTimeImmutable('2026-12-06 10:00:00', $shanghai);
        foreach ([
            ['0 0 12 * * ?', '2026-12-06 12:00:00'],
            ['0 0 12 * * ? *', '2026-12-06 12:00:00'],
            ['0 99 * * * ?', '2026-12-06 10:01:00'], // 99 被当作「*」
            ['0 0 0 ? * MON#3', '2026-12-21 00:00:00'],
            ['0 0 0 ? * MONFOO', '2026-12-07 00:00:00'], // 名称之后多余的字符被忽略
            ['0 0 0 ? * mon', '2026-12-07 00:00:00'],
            ['0 0 0 ? * ſun', '2026-12-13 00:00:00'], // Java toUpperCase：ſ 为 S
            ['0 0 0 ? * 1#３', '2026-12-20 00:00:00'], // Integer#parseInt 接受全角数字
        ] as [$expression, $first]) {
            $next = CronExpression::parse($expression)->nextValidTimeAfter($start, $shanghai);
            self::assertNotNull($next, $expression);
            self::assertSame($first, $next->format('Y-m-d H:i:s'), $expression);
            self::assertSame('Asia/Shanghai', $next->getTimezone()->getName());
        }
        foreach (['0 0 0 ? ? ?', '0 0 0 * * *', '0 0 0 * *', '0 0 0 L-31 * ?', '0 0 0 ? * MON#6', ''] as $expression) {
            self::assertFalse(CronExpression::isValid($expression), $expression);
        }
        try {
            CronExpression::parse('0 0 0 * *');
            self::fail('应拒绝');
        } catch (InvalidCronException $e) {
            self::assertSame('CRON 表达式不正确', $e->getMessage());
            self::assertSame('Unexpected end of expression.', $e->getReason());
        }
        // 「2025」年已过：有效但没有下一次触发（Quartz 调度时报「will never fire」）
        self::assertNull(CronExpression::parse('0 0 0 1 1 ? 2025')->nextValidTimeAfter($start, $shanghai));
        // 秒字段只有逗号：解析通过（StringTokenizer 跳过空串），计算时取空集合的 first() 抛异常
        $cron = CronExpression::parse(', 0 0 ? * *');
        $this->expectException(CronComputeException::class);
        $this->expectExceptionMessage('计算 CRON 表达式 ", 0 0 ? * *" 的下一次触发时间失败：NoSuchElementException');
        $cron->nextValidTimeAfter($start, $shanghai);
    }

    public function testNextTimes(): void
    {
        $utc = new \DateTimeZone('UTC');
        $start = new \DateTimeImmutable('2026-12-06 10:00:03.500', $utc);
        $times = CronExpression::parse('0/10 * * * * ?')->nextTimes($start, 3, $utc);
        self::assertSame(
            ['10:00:10.000', '10:00:20.000', '10:00:30.000'],
            array_map(static fn(\DateTimeImmutable $t): string => $t->format('H:i:s.v'), $times),
        );
        self::assertCount(1, CronExpression::parse('0 0 0 1 1 ? 2027')->nextTimes($start, 5, $utc));
    }

    /** 同 Go tzdataMatchesJDK：JDK 17.0.17 的 Africa/Casablanca 在 2026-11 为 +01。 */
    private static function tzdataMatchesJdk(\DateTimeZone $zone): bool
    {
        if ($zone->getName() !== 'Africa/Casablanca') {
            return true;
        }

        return $zone->getOffset(new \DateTimeImmutable('@1793487659')) === 3600;
    }

    private static function validWithin(string $expression, float $seconds): bool
    {
        $started = microtime(true);
        try {
            CronExpression::parse($expression, self::JAVA_MAX_YEAR);
            $valid = true;
        } catch (InvalidCronException) {
            $valid = false;
        }
        self::assertLessThan($seconds, microtime(true) - $started, "{$expression} 超时");

        return $valid;
    }

    private static function probe(string $expression, int $start, \DateTimeZone $zone): string
    {
        try {
            $cron = CronExpression::parse($expression, self::JAVA_MAX_YEAR);
        } catch (InvalidCronException) {
            return 'INVALID';
        }
        $parts = [];
        $at = $start;
        for ($k = 0; $k < 5; $k++) {
            try {
                $next = $cron->nextAfterMillis($at, $zone);
            } catch (CronComputeException) {
                $parts[] = 'EXC';
                break;
            }
            if ($next === null) {
                $parts[] = 'END';
                break;
            }
            $parts[] = (string) $next;
            $at = $next;
        }

        return implode("\t", $parts);
    }
}
