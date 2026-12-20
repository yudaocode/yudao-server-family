<?php

declare(strict_types=1);

namespace tests\Unit\framework\web\binding;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\Params;
use PHPUnit\Framework\TestCase;

/**
 * 参数表与 `@RequestParam` 的转换。查询对象（`@ModelAttribute`）的绑定见 QueryBinderTest。
 */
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
