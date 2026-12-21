<?php

declare(strict_types=1);

namespace tests\Unit\framework\web\binding;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\Params;
use app\framework\web\binding\QueryBinder;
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
        // 超过微秒按微秒四舍五入（照 pgjdbc、Connector/J 写参数时的舍入）
        yield 'ISO 7 位小数' => ['2031-03-02T00:00:00.1234567', '2031-03-02 00:00:00.123457'];
        yield 'ISO 7 位小数舍去' => ['2031-03-02T00:00:00.1234564', '2031-03-02 00:00:00.123456'];
        yield 'ISO 9 位小数' => ['2031-03-02T00:00:00.123456789', '2031-03-02 00:00:00.123457'];
        yield 'ISO 9 位小数逢 5 进位' => ['2031-03-02T00:00:00.123456500', '2031-03-02 00:00:00.123457'];
        yield 'ISO 进位到下一秒' => ['2031-03-02T00:00:00.999999900', '2031-03-02 00:00:01.000000'];
        yield 'ISO 保留当天末微秒' => ['2031-03-02T23:59:59.9999994', '2031-03-02 23:59:59.999999'];
        yield 'ISO 进位到下一天' => ['2031-03-02T23:59:59.9999995', '2031-03-03 00:00:00.000000'];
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

    /**
     * 单个 LocalDateTime 字段（执行日志分页的 beginTime、endTime）：全是 Character.isWhitespace 空白（含全角空格）按 null，
     * 有文本时不去首尾空白（Go `TestPropTimeMatchesSpring` 的 Spring 6.2.19 实跑结论）。
     */
    public function testPropTime(): void
    {
        $zone = new \DateTimeZone('Asia/Shanghai');
        $time = static function (string ...$values) use ($zone): ?\DateTimeImmutable {
            $binder = new QueryBinder(new Params($values === [] ? [] : ['t' => array_values($values)]), $zone);
            $value = $binder->time('t', QueryBinder::FORMAT_FIRST);
            $binder->check();

            return $value;
        };

        self::assertNull($time());
        foreach (['', ' ', "\u{3000}", " \t"] as $blank) {
            self::assertNull($time($blank), bin2hex($blank));
        }
        $parsed = $time('2031-03-02 04:05:06', '2000-01-01 00:00:00');
        self::assertNotNull($parsed);
        self::assertSame('2031-03-02 04:05:06', $parsed->format('Y-m-d H:i:s'));
        self::assertNotNull($time('2031-03-02t04:05'));
        foreach ([' 2031-03-02 04:05:06', "2031-03-02 04:05:06\u{3000}", '2031-03-02 04:05:06.1', "\u{a0}", "\u{feff}", 'bad'] as $bad) {
            try {
                $time($bad);
                self::fail(bin2hex($bad) . ' 应为类型错误');
            } catch (ServiceException $e) {
                self::assertSame(400, $e->errorCode);
                self::assertStringContainsString("for property 't'", $e->errorMsg);
                self::assertStringEndsWith('for value [' . $bad . ']', $e->errorMsg);
            }
        }
        // 目标类型按 JobLogPageReqVO.beginTime 的注解声明顺序（先 @DateTimeFormat 后 @Schema），同 Spring TypeDescriptor#toString；
        // 共用 E2E test_infra_job.test_job_log_date_binding 按固定 Java 绑定真实 VO 的实跑断言同一文案
        try {
            $time('bad');
            self::fail('bad 应为类型错误');
        } catch (ServiceException $e) {
            self::assertSame("请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' "
                . "for property 't'; Failed to convert from type [java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat "
                . '@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime] for value [bad]', $e->errorMsg);
        }
    }
}
