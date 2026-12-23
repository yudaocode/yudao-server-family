<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\Params;
use app\framework\web\binding\QueryBinder;
use app\framework\web\binding\SpringNumbers;
use app\framework\web\Validation;
use PHPUnit\Framework\TestCase;

/**
 * Spring 6.2 请求参数绑定的规则（与 Go `web` 包已实跑 Spring 6.2.19 核对的结果一致）：整数解析与报错文案、
 * `@RequestParam List<Long>` 的 null 成员与空集合、查询对象的转换错误先于 @Valid 且按参数名排序、时间区间、@Email。
 */
final class SpringBindingTest extends TestCase
{
    private const MISMATCH = "请求参数类型错误:Method parameter '";

    public function testParseInteger(): void
    {
        $cases = [
            ['12', 64, 12], ['+7', 64, 7], ['-0', 64, 0], ['007', 64, 7], ['0x1F', 64, 31], ['0X10', 64, 16], ['#ff', 64, 255],
            ['-0x10', 64, -16], ['0x', 64, null], ['0x1g', 64, null], ['1.5', 64, null], ['', 64, null], ['+', 64, null],
            ['9223372036854775807', 64, PHP_INT_MAX], ['-9223372036854775808', 64, PHP_INT_MIN], ['9223372036854775808', 64, null],
            ['0x7fffffffffffffff', 64, PHP_INT_MAX], ['0x8000000000000000', 64, null], ['-0x8000000000000000', 64, PHP_INT_MIN],
            ['2147483647', 32, 2147483647], ['2147483648', 32, null], ['-2147483648', 32, -2147483648], ['１', 64, null],
        ];
        foreach ($cases as [$text, $bits, $expected]) {
            self::assertSame($expected, SpringNumbers::parseInteger($text, $bits), $text . '/' . $bits);
        }
    }

    public function testNumberErrorAndWhitespace(): void
    {
        self::assertSame('For input string: "abc"', SpringNumbers::numberError('abc'));
        self::assertSame('For input string: "1g" under radix 16', SpringNumbers::numberError('0x1g'));
        self::assertSame('For input string: "-zz" under radix 16', SpringNumbers::numberError('-#zz'));
        self::assertSame('Sign character in wrong position', SpringNumbers::numberError('0x-1'));
        // Character.isWhitespace：不含不换行空格
        self::assertSame("12\u{00A0}", SpringNumbers::trimAllWhitespace(" 1\t2\u{3000}\u{2028}\u{00A0}"));
        self::assertFalse(SpringNumbers::hasText(" \t\u{3000}"));
        self::assertTrue(SpringNumbers::hasText("\u{00A0}"));
        self::assertSame([true, false, null], [SpringNumbers::parseBool(' On '), SpringNumbers::parseBool('NO'), SpringNumbers::parseBool(' ')]);
    }

    public function testRequestParamLongList(): void
    {
        $list = Params::parse('ids=1,%202%20,,3')->requiredLongList('ids');
        self::assertSame([[1, 2, 3], 2, [1, 2]], [$list->values, $list->nullAt, $list->beforeNull()]);
        $list = Params::parse('ids=,')->requiredLongList('ids');
        self::assertSame([[], 0, true], [$list->values, $list->nullAt, $list->hasNull()]);
        $list = Params::parse('ids=')->requiredLongList('ids');
        self::assertSame([[], -1], [$list->values, $list->nullAt]);
        // 多个值逐个转换，不再按逗号拆
        self::assertSame([5, 6], Params::parse('ids=5&ids=6')->requiredLongList('ids')->values);
        // name 完全不存在时回退 name[]；两者都有时只用 name
        self::assertSame([7, 8], Params::parse('ids%5B%5D=7&ids%5B%5D=8')->requiredLongList('ids')->values);
        self::assertSame([1], Params::parse('ids=1&ids%5B%5D=9')->requiredLongList('ids')->values);

        self::assertMismatch(
            static fn() => Params::parse('ids=1,%20x%20,2')->requiredLongList('ids'),
            "ids': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; For input string: \"1,x,2\"",
        );
        self::assertMismatch(
            static fn() => Params::parse('ids=1&ids=0x1g')->requiredLongList('ids'),
            "ids': Failed to convert value of type 'java.lang.String[]' to required type 'java.util.List'; For input string: \"1g\" under radix 16",
        );
        $this->expectExceptionObject(ServiceException::missingParam('ids'));
        Params::parse('other=1')->requiredLongList('ids');
    }

    public function testRequestParamScalars(): void
    {
        self::assertSame(16, Params::parse('id=0x10')->requiredLong('id'));
        self::assertSame(3, Params::parse('id=3&id=x')->optionalLong('id'));
        self::assertMismatch(
            static fn() => Params::parse('id=x&id=3')->optionalLong('id'),
            "id': Failed to convert value of type 'java.lang.String[]' to required type 'java.lang.Long'; For input string: \"x,3\"",
        );
        self::assertMismatch(
            static fn() => Params::parse('n=2147483648')->optionalInt('n'),
            "n': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Integer'; For input string: \"2147483648\"",
        );
        self::assertMismatch(
            static fn() => Params::parse('b=%20maybe')->optionalBool('b'),
            "b': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Boolean'; Invalid boolean value [ maybe]",
        );
        self::assertNull(Params::parse('b=%20')->optionalBool('b'));
    }

    public function testQueryBinderOrdersConversionErrorsBeforeValidation(): void
    {
        $zone = new \DateTimeZone('Asia/Shanghai');
        $binder = new QueryBinder(Params::parse('status=x&pageSize=0&code=a&id=y'), $zone);
        self::assertSame('a', $binder->string('code'));
        $binder->int('status');
        $binder->long('id');
        $binder->page(true);
        try {
            $binder->check();
            self::fail('应当抛出转换错误');
        } catch (ServiceException $e) {
            // 参数名排序：id < status
            self::assertSame("请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Long' "
                . "for property 'id'; For input string: \"y\"", $e->errorMsg);
        }

        $binder = new QueryBinder(Params::parse('pageSize=0'), $zone);
        $binder->validate(static fn() => throw ServiceException::invalidParam('先登记的校验'));
        $page = $binder->page(true);
        self::assertSame([1, 0], [$page->pageNo, $page->pageSize]);
        self::assertInvalid(static fn() => $binder->check(), '先登记的校验');

        foreach (['pageNo=' => '页码不能为空', 'pageNo=0' => '页码最小值为 1', 'pageSize=%20' => '每页条数不能为空',
            'pageSize=201' => '每页条数最大值为 200'] as $query => $message) {
            $binder = new QueryBinder(Params::parse($query), $zone);
            $binder->page(true);
            self::assertInvalid(static fn() => $binder->check(), $message);
        }
        // 不带 @Valid：空值照样绑定为 null，交给分页时按系统异常处理
        $binder = new QueryBinder(Params::parse('pageNo=&pageSize=-1'), $zone);
        $page = $binder->page(false);
        $binder->check();
        self::assertSame([true, -1], [$page->noNull, $page->pageSize]);
    }

    public function testTimeRange(): void
    {
        $zone = new \DateTimeZone('Asia/Shanghai');
        $range = static function (string $query) use ($zone): array {
            $binder = new QueryBinder(Params::parse($query), $zone);
            $range = $binder->timeRange('t', [QueryBinder::DATE_TIME_FORMAT]);
            $binder->check();

            return $range;
        };
        [$from, $to] = $range('t%5B0%5D=2026-01-02%2003:04:05&t%5B1%5D=2026-02-03T04:05');
        self::assertSame(['2026-01-02 03:04:05', '2026-02-03 04:05:00'], [$from?->format('Y-m-d H:i:s'), $to?->format('Y-m-d H:i:s')]);
        [$from, $to] = $range('t=2026-01-02%2003:04:05,');
        self::assertSame(['2026-01-02 03:04:05', null], [$from?->format('Y-m-d H:i:s'), $to]);
        [$from, $to] = $range('t=&t=2026-01-02%2003:04:05');
        self::assertSame([null, '2026-01-02 03:04:05'], [$from, $to?->format('Y-m-d H:i:s')]);
        // 下标写法的一项：属性名带下标、来源是 String、目标类型带注解（Spring 6.2.19 实跑，time_range/spring_probe.tsv 第 7 行）
        self::assertInvalid(
            static fn() => $range('t%5B0%5D=2026-02-30%2000:00:00'),
            "Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' for property 't[0]'; "
            . 'Failed to convert from type [java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat '
            . 'java.time.LocalDateTime] for value [2026-02-30 00:00:00]',
        );
    }

    public function testEmail(): void
    {
        foreach (['a@b', 'user.name+tag@example.com', '"a b"@c.cn', '中文@例子.中国', 'a@[127.0.0.1]', 'a@[999.0.0.1]', 'a@[IPv6:::1]', 'a@[ipv6:FE80::1]', 'a@[IPv6:::ffff:1.2.3.4]', str_repeat('a', 64) . '@b.c'] as $valid) {
            self::assertTrue(Validation::isEmail($valid), $valid);
        }
        foreach (['x', 'a@', '@b', 'a b@c.com', 'a..b@c', 'a@b.', 'a@-b', 'a@[::1]', 'a@[1.2.3]', 'a@[abc]', 'a@[IPv6:1.2.3.4]', 'a@[IPv6:1::2::3]', str_repeat('a', 65) . '@b.c', 'a@' . str_repeat('b', 64) . '.c'] as $invalid) {
            self::assertFalse(Validation::isEmail($invalid), $invalid);
        }
    }

    private static function assertMismatch(\Closure $call, string $detail): void
    {
        try {
            $call();
            self::fail('应当抛出类型错误');
        } catch (ServiceException $e) {
            self::assertSame([400, self::MISMATCH . $detail], [$e->errorCode, $e->errorMsg]);
        }
    }

    private static function assertInvalid(\Closure $call, string $message): void
    {
        try {
            $call();
            self::fail('应当抛出参数错误');
        } catch (ServiceException $e) {
            self::assertSame([400, '请求参数不正确:' . $message], [$e->errorCode, $e->errorMsg]);
        }
    }
}
