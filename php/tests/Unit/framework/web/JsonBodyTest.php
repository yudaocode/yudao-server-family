<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\exception\ServiceException;
use app\framework\web\JsonBody;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

final class JsonBodyTest extends TestCase
{
    public function testContentType(): void
    {
        self::assertTrue(JsonBody::isJson('application/json'));
        self::assertTrue(JsonBody::isJson('Application/JSON; charset=UTF-8'));
        self::assertTrue(JsonBody::isJson('application/vnd.api+json'));
        self::assertFalse(JsonBody::isJson('text/plain'));
        self::assertFalse(JsonBody::isJson(''));
    }

    public function testUnsupportedContentType(): void
    {
        $this->expectExceptionObject(ServiceException::raw(400, "请求类型不正确:Content-Type 'application/octet-stream' is not supported"));

        JsonBody::decode('', '{}');
    }

    /**
     * @return iterable<string, array{string, string}>
     */
    public static function badBodies(): iterable
    {
        yield '空体' => ['', '请求参数类型错误: request body 缺失'];
        yield 'null' => ['null', '请求参数类型错误: request body 缺失'];
        yield '只有空白' => [" \n", '请求参数类型错误'];
        yield '数组根' => ['[1]', '请求参数类型错误'];
        yield '字符串根' => ['"x"', '请求参数类型错误'];
    }

    #[DataProvider('badBodies')]
    public function testBadBodies(string $body, string $message): void
    {
        try {
            JsonBody::decode('application/json', $body);
            self::fail('应当失败');
        } catch (ServiceException $e) {
            self::assertSame(400, $e->errorCode);
            self::assertSame($message, $e->errorMsg);
        }
    }

    public function testSyntaxErrorIsSystemError(): void
    {
        $this->expectException(\RuntimeException::class);
        $this->expectExceptionMessage('请求体不是合法的 JSON');

        JsonBody::decode('application/json', '{"a":');
    }

    public function testBomAndLastDuplicateWins(): void
    {
        $object = JsonBody::decode('application/json', "\xEF\xBB\xBF" . '{"a":"1","a":"2"}');

        self::assertSame(['a' => '2', 'b' => null], JsonBody::bind($object, ['a' => 'string', 'b' => 'string']));
    }

    public function testStringCoercion(): void
    {
        $object = JsonBody::decode('application/json', '{"n":12,"f":1.5,"b":true,"s":"x"}');

        self::assertSame(['n' => '12', 'f' => '1.5', 'b' => 'true', 's' => 'x'], JsonBody::bind($object, ['n' => 'string', 'f' => 'string', 'b' => 'string', 's' => 'string']));
    }

    public function testStringRejectsObject(): void
    {
        $this->expectExceptionObject(ServiceException::typeMismatch('s'));

        JsonBody::convert('s', 'string', new \stdClass());
    }

    public function testIntegerCoercion(): void
    {
        self::assertSame(5, JsonBody::convert('x', 'int', ' 5 '));
        self::assertSame(-7, JsonBody::convert('x', 'int', '-007'));
        self::assertNull(JsonBody::convert('x', 'int', ''));
        self::assertNull(JsonBody::convert('x', 'long', 'null'));
        self::assertSame(3, JsonBody::convert('x', 'int', 3.9));
        self::assertSame(-3, JsonBody::convert('x', 'int', -3.9));
        self::assertSame(PHP_INT_MAX, JsonBody::convert('x', 'long', '9223372036854775807'));
    }

    public function testIntegerStringMismatch(): void
    {
        $this->expectExceptionObject(ServiceException::typeMismatch('1x'));

        JsonBody::convert('x', 'int', ' 1x ');
    }

    public function testIntegerOverflowString(): void
    {
        $this->expectExceptionObject(ServiceException::typeMismatch('2147483648'));

        JsonBody::convert('x', 'int', '2147483648');
    }

    public function testIntegerOverflowNumberIsSystemError(): void
    {
        $this->expectException(\RuntimeException::class);

        JsonBody::convert('x', 'int', 2147483648);
    }

    public function testIntegerRejectsBool(): void
    {
        $this->expectExceptionObject(ServiceException::typeMismatch('x'));

        JsonBody::convert('x', 'int', true);
    }

    public function testBoolCoercion(): void
    {
        self::assertTrue(JsonBody::convert('b', 'bool', 2));
        self::assertFalse(JsonBody::convert('b', 'bool', 0));
        self::assertTrue(JsonBody::convert('b', 'bool', ' TRUE '));
        self::assertFalse(JsonBody::convert('b', 'bool', 'False'));
        self::assertNull(JsonBody::convert('b', 'bool', ''));
    }

    public function testBoolRejectsFloatAndText(): void
    {
        try {
            JsonBody::convert('b', 'bool', 1.0);
            self::fail('应当失败');
        } catch (ServiceException $e) {
            self::assertSame('请求参数类型错误:b', $e->errorMsg);
        }
        $this->expectExceptionObject(ServiceException::typeMismatch('yes'));
        JsonBody::convert('b', 'bool', 'yes');
    }
}
