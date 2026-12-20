<?php

declare(strict_types=1);

namespace tests\Unit\framework\web\binding;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\Params;
use app\framework\web\LocalDate;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

final class ParamsTest extends TestCase
{
    public function testKeepsDotsBracketsAndOrder(): void
    {
        $params = Params::parse('a.b=1&ids%5B0%5D=2&name=a+b%20c&a.b=3&&flag');

        self::assertSame(['1', '3'], $params->all('a.b'));
        self::assertSame('2', $params->first('ids[0]'));
        self::assertSame('a b c', $params->first('name'));
        self::assertSame('', $params->first('flag'));
        self::assertNull($params->first('a_b'));
    }

    public function testMergeQueryFirst(): void
    {
        $merged = Params::parse('x=1')->merge(Params::parse('x=2&y=3'));

        self::assertSame('1,2', $merged->requiredString('x'));
        self::assertSame('3', $merged->optionalString('y'));
        self::assertNull($merged->optionalString('z'));
        self::assertSame('d', Params::parse('z=')->stringOrDefault('z', 'd'));
    }

    public function testParameterCountLimit(): void
    {
        $text = implode('&', array_map(static fn(int $i): string => 'p' . $i . '=1', range(1, Params::MAX_PARAMETERS + 5)));

        self::assertCount(Params::MAX_PARAMETERS, Params::parse($text)->toArray());
    }

    public function testRequiredStringMissing(): void
    {
        $this->expectExceptionObject(ServiceException::missingParam('refreshToken'));

        Params::parse('')->requiredString('refreshToken');
    }

    public function testRequiredStringList(): void
    {
        // 同 Go TestRequiredStringList：单个值按逗号拆分并 String#trim，多个值原样
        self::assertSame(['a', 'b', ''], Params::parse('t=+a+,b,')->requiredStringList('t'));
        self::assertSame([], Params::parse('t=')->requiredStringList('t'));
        self::assertSame([' a', 'b,c'], Params::parse('t=+a&t=b,c')->requiredStringList('t'));
        self::assertSame(["x\u{3000}"], Params::parse('t=%09x%E3%80%80%00')->requiredStringList('t'));

        $this->expectExceptionObject(ServiceException::missingParam('t'));
        Params::parse('')->requiredStringList('t');
    }

    public function testStringFallsBackToBracketName(): void
    {
        // Spring 6.2 RequestParamMethodArgumentResolver#resolveName：name 不存在时读 name[]，两者都有只用 name
        self::assertSame('k1', Params::parse('key%5B%5D=k1')->requiredString('key'));
        self::assertSame('k1,k2', Params::parse('key[]=k1&key[]=k2')->requiredString('key'));
        self::assertSame('plain', Params::parse('key[]=bracket&key=plain')->requiredString('key'));
        self::assertSame('k1', Params::parse('key[]=k1')->optionalString('key'));
        self::assertNull(Params::parse('key[0]=k1')->optionalString('key'));
        $this->expectExceptionObject(ServiceException::missingParam('key'));
        Params::parse('key[0]=k1')->requiredString('key');
    }

    /**
     * LocalDateTime[] 查询字段：Spring 转换数组的每一项，Mapper 只用前两项。
     *
     * @return iterable<string, array{string, ?string, ?string}>
     */
    public static function timeRanges(): iterable
    {
        yield '重复参数，第三项有效' => ['t=2026-01-01 00:00:00&t=2026-01-02 00:00:00&t=2026-01-03 00:00:00', '2026-01-01 00:00:00', '2026-01-02 00:00:00'];
        yield '逗号分隔，第三项有效' => ['t=2026-01-01 00:00:00,2026-01-02 00:00:00,2026-01-03T00:00', '2026-01-01 00:00:00', '2026-01-02 00:00:00'];
        yield '下标，第三项有效' => ['t[1]=2026-01-02 00:00:00&t[2]=2026-01-03 00:00:00&t[0]=2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-01-02 00:00:00'];
        yield '下标只有第三项' => ['t[2]=2026-01-03 00:00:00', null, null];
        yield '第三项为空' => ['t=2026-01-01 00:00:00&t=2026-01-02 00:00:00&t=', '2026-01-01 00:00:00', '2026-01-02 00:00:00'];
        yield '下标带 []' => ['t[]=2026-01-01 00:00:00&t[]=2026-01-02 00:00:00', '2026-01-01 00:00:00', '2026-01-02 00:00:00'];
    }

    #[DataProvider('timeRanges')]
    public function testTimeRangeConvertsEveryElement(string $query, ?string $from, ?string $to): void
    {
        $zone = new \DateTimeZone('Asia/Shanghai');
        [$start, $end] = Params::parse(str_replace(' ', '%20', $query))->propTimeRange('t', $zone);

        self::assertSame($from, $start?->format('Y-m-d H:i:s'));
        self::assertSame($to, $end?->format('Y-m-d H:i:s'));
    }

    /**
     * @return iterable<string, array{string}>
     */
    public static function badTimeRanges(): iterable
    {
        yield '重复参数，第三项无效' => ['t=2026-01-01 00:00:00&t=2026-01-02 00:00:00&t=bad'];
        yield '逗号分隔，第三项无效' => ['t=2026-01-01 00:00:00,2026-01-02 00:00:00,bad'];
        yield '下标，第三项无效' => ['t[0]=2026-01-01 00:00:00&t[1]=2026-01-02 00:00:00&t[2]=bad'];
        yield '下标，第十一项无效' => ['t[0]=2026-01-01 00:00:00&t[10]=bad'];
    }

    #[DataProvider('badTimeRanges')]
    public function testTimeRangeRejectsInvalidLaterElement(string $query): void
    {
        try {
            Params::parse(str_replace(' ', '%20', $query))->propTimeRange('t', new \DateTimeZone('Asia/Shanghai'));
            self::fail('应当抛出绑定错误');
        } catch (ServiceException $e) {
            self::assertSame(400, $e->errorCode);
            self::assertStringContainsString("for property 't'", $e->errorMsg);
            self::assertStringEndsWith('for value [bad]', $e->errorMsg);
        }
    }

    /**
     * 代码生成 DATE 列的查询（16bb5e2，固定 Java MVC 实测）：单个 LocalDate 只接受 yyyy-MM-dd；LocalDate[] 带
     * yyyy-MM-dd HH:mm:ss 格式，纯日期与空格分隔的日期时间可以，T 分隔不行。
     */
    public function testDateMatchesSpringLocalDateBinding(): void
    {
        self::assertSame('2000-01-02', Params::parse('d=2000-01-02')->propDate('d')?->toString());
        self::assertNull(Params::parse('d=%20')->propDate('d'));
        self::assertNull(Params::parse('')->propDate('d'));
        foreach (['2000-01-02 12:00:00', '2000-01-02T12:00:00', '2000-02-30', ' 2000-01-02'] as $text) {
            try {
                Params::parse('d=' . rawurlencode($text))->propDate('d');
                self::fail('应当抛出绑定错误：' . $text);
            } catch (ServiceException $e) {
                self::assertSame(400, $e->errorCode);
                self::assertSame("请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type "
                    . "'java.time.LocalDate' for property 'd'; Failed to convert from type [java.lang.String] to type "
                    . '[@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDate] for value [' . $text . ']', $e->errorMsg);
            }
        }
    }

    public function testDateRangeMatchesSpringLocalDateArrayBinding(): void
    {
        foreach (['2000-01-02', '2000-01-02 12:00:00', '2000-01-02 23:59:59'] as $text) {
            [$from, $to] = Params::parse('d=' . rawurlencode($text) . '&d=' . rawurlencode($text))->propDateRange('d');
            self::assertSame('2000-01-02', $from?->toString(), $text);
            self::assertSame('2000-01-02', $to?->toString(), $text);
        }
        [$from, $to] = Params::parse('d[1]=2000-01-03&d[0]=2000-01-01%2000:00:00')->propDateRange('d');
        self::assertSame(['2000-01-01', '2000-01-03'], [$from?->toString(), $to?->toString()]);
        self::assertSame([null, null], Params::parse('d=,')->propDateRange('d'));
        foreach (['2000-01-02T12:00:00', '2000-02-30', '2000-01-02 24:00:00'] as $text) {
            try {
                Params::parse('d=2000-01-01&d=' . rawurlencode($text))->propDateRange('d');
                self::fail('应当抛出绑定错误：' . $text);
            } catch (ServiceException $e) {
                self::assertSame(400, $e->errorCode);
                self::assertSame("请求参数不正确:Failed to convert property value of type 'java.lang.String[]' to required type "
                    . "'java.time.LocalDate[]' for property 'd'; Failed to convert from type [java.lang.String] to type "
                    . '[java.time.LocalDate] for value [' . $text . ']', $e->errorMsg);
            }
        }
    }

    /**
     * 固定 Java 9be291b8 生成的 PageReqVO（EQ 为 `@Schema LocalDate`，BETWEEN 为 `@Schema @DateTimeFormat LocalDate[]`）经 Spring
     * MVC 6.2.19 实跑的 41 组查询（`tests/fixtures/framework/web/date_query/java_9be291b8.tsv`：条件、查询串、Java 的响应），
     * 逐条比较业务码、文案与绑定结果（BETWEEN 只比前两项，Mapper 只用前两项）。
     */
    public function testDateQueryMatchesFixedJava(): void
    {
        self::replayDateQueryFixture('java_9be291b8.tsv', 41);
    }

    /**
     * BETWEEN 普通写法、`name[]` 与下标写法混用：Java 不看参数出现的先后（普通写法先设置、下标按参数名排序随后、回退的
     * `name[]` 最后整体替换），非法下标（非整数、为负、256 及以上）按系统异常。同一份生成 PageReqVO 的 Spring MVC 实跑 30 组
     * （`java_9be291b8_mixed.tsv`，含 5dd317b 复核的 `birthDate=2000-01-02` 与 `birthDate[1]=2000-01-02` 两种顺序）。
     */
    public function testDateRangeMixedOrderMatchesFixedJava(): void
    {
        self::replayDateQueryFixture('java_9be291b8_mixed.tsv', 30);
    }

    private static function replayDateQueryFixture(string $file, int $count): void
    {
        $lines = file(__DIR__ . '/../../../../fixtures/framework/web/date_query/' . $file, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        self::assertCount($count, $lines);
        foreach ($lines as $line) {
            [$kind, $query, $json] = explode("\t", $line, 3);
            /** @var array{code: int, msg?: string, parsed?: string} $java */
            $java = json_decode($json, true, 8, JSON_THROW_ON_ERROR);
            if ($java['code'] === 0) {
                $parsed = $java['parsed'] ?? 'null';
                if ($kind === 'between') {
                    $items = $parsed === 'null' || $parsed === '[]' ? [] : explode(', ', substr($parsed, 1, -1));
                    $parsed = array_map(static fn(?string $item): ?string => $item === 'null' ? null : $item, [$items[0] ?? null, $items[1] ?? null]);
                }
                $expected = ['code' => 0, 'parsed' => $parsed];
            } else {
                $expected = ['code' => $java['code'], 'msg' => $java['msg'] ?? ''];
            }
            $params = Params::parse($query);
            try {
                $actual = ['code' => 0, 'parsed' => $kind === 'eq'
                    ? ($params->propDate('birthDate')?->toString() ?? 'null')
                    : array_map(static fn(?LocalDate $date): ?string => $date?->toString(), $params->propDateRange('birthDate'))];
            } catch (ServiceException $e) {
                $actual = ['code' => $e->errorCode, 'msg' => $e->errorMsg];
            } catch (\RuntimeException) {
                $actual = ['code' => 500, 'msg' => '系统异常'];
            }
            self::assertSame($expected, $actual, $kind . ' ' . $query);
        }
    }

    public function testRequiredLong(): void
    {
        self::assertSame(9223372036854775807, Params::parse('id=9223372036854775807')->requiredLong('id'));
        self::assertSame(-12, Params::parse('id=-12')->requiredLong('id'));
        self::assertSame(7, Params::parse('id=%2007%20')->requiredLong('id'));
    }

    public function testRequiredLongMismatchMessage(): void
    {
        try {
            Params::parse('id=abc')->requiredLong('id');
            self::fail('应当抛出类型错误');
        } catch (ServiceException $e) {
            self::assertSame(400, $e->errorCode);
            self::assertSame("请求参数类型错误:Method parameter 'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"abc\"", $e->errorMsg);
        }
    }

    public function testRequiredLongOverflowAndBlank(): void
    {
        try {
            Params::parse('id=9223372036854775808')->requiredLong('id');
            self::fail('应当抛出类型错误');
        } catch (ServiceException $e) {
            self::assertStringContainsString('For input string: "9223372036854775808"', $e->errorMsg);
        }
        $this->expectExceptionObject(ServiceException::missingParam('id'));
        Params::parse('id=%20')->requiredLong('id');
    }
}
