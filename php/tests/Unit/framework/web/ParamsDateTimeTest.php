<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\web\Params;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * 查询参数 `LocalDateTime`（@DateTimeFormat yyyy-MM-dd HH:mm:ss，Spring 6.2.19 TemporalAccessorParser 失败后回退
 * LocalDateTime.parse）。接受与拒绝的期望来自 b699167 独立验收的 JDK 实跑（java-qtime.txt）与 ISO_LOCAL_DATE_TIME 的定义。
 */
final class ParamsDateTimeTest extends TestCase
{
    /**
     * @return iterable<string, array{string, string}>
     */
    public static function accepted(): iterable
    {
        yield '严格格式' => ['2031-03-02 04:05:06', '2031-03-02 04:05:06.000000'];
        yield 'ISO 只到分' => ['2031-03-02T00:00', '2031-03-02 00:00:00.000000'];
        yield 'ISO 到秒' => ['2031-03-02T00:00:00', '2031-03-02 00:00:00.000000'];
        yield 'ISO 小写 t' => ['2031-03-02t00:00:00', '2031-03-02 00:00:00.000000'];
        yield 'ISO 6 位小数' => ['2031-03-02T00:00:00.123456', '2031-03-02 00:00:00.123456'];
        yield 'ISO 7 位小数' => ['2031-03-02T00:00:00.1234567', '2031-03-02 00:00:00.123456'];
        yield 'ISO 9 位小数' => ['2031-03-02T00:00:00.123456789', '2031-03-02 00:00:00.123456'];
        yield 'ISO 结尾的点' => ['2031-03-02T00:00:00.', '2031-03-02 00:00:00.000000'];
    }

    #[DataProvider('accepted')]
    public function testAccepted(string $text, string $expected): void
    {
        $zone = new \DateTimeZone('Asia/Shanghai');
        $parsed = Params::parseDateTime($text, $zone);

        self::assertInstanceOf(\DateTimeImmutable::class, $parsed);
        self::assertSame($expected . ' Asia/Shanghai', $parsed->format('Y-m-d H:i:s.u e'));
    }

    /**
     * @return iterable<string, array{string}>
     */
    public static function rejected(): iterable
    {
        yield '只有小时' => ['2031-03-02T00'];
        yield '24 点' => ['2031-03-02T24:00:00'];
        yield '不存在的日期' => ['2031-02-30T00:00'];
        yield '带 Z' => ['2031-03-02T00:00:00Z'];
        yield '带偏移' => ['2031-03-02T00:00:00+08:00'];
        yield '带区域' => ['2031-03-02T00:00:00+08:00[Asia/Shanghai]'];
        yield '10 位小数' => ['2031-03-02T00:00:00.1234567890'];
        yield '带符号年份' => ['+2031-03-02T00:00:00'];
        yield '5 位年份' => ['12031-03-02T00:00:00'];
        yield '严格格式缺秒' => ['2031-03-02 00:00'];
        yield '只有日期' => ['2031-03-02'];
    }

    #[DataProvider('rejected')]
    public function testRejected(string $text): void
    {
        self::assertNull(Params::parseDateTime($text, new \DateTimeZone('Asia/Shanghai')));
    }
}
