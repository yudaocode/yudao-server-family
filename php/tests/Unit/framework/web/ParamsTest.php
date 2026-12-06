<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\exception\ServiceException;
use app\framework\web\Params;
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
