<?php

declare(strict_types=1);

namespace tests\Unit\framework\web\json;

use app\framework\common\exception\ServiceException;
use app\framework\web\json\IncompleteJsonObject;
use app\framework\web\json\JsonBigInteger;
use app\framework\web\json\JsonBody;
use app\infra\codegen\CodegenUpdateReqVO;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

final class IncompleteJsonObjectTest extends TestCase
{
    private const LOGIN = ['username' => 'string', 'password' => 'string'];

    /**
     * 与 e2e/php/test_php_json_root.py 的 JAVA_CONTAINER 同一组输入（Java 9be291b 实跑），按登录请求的字段类型绑定。
     *
     * @return iterable<string, array{string, ?string}>
     */
    public static function javaContainerCases(): iterable
    {
        yield 'root [' => ['[', '请求参数类型错误'];
        yield 'root ["sample"' => ['["sample"', '请求参数类型错误'];
        yield 'root [{}' => ['[{}', '请求参数类型错误'];
        yield 'root []]' => ['[]]', '请求参数类型错误'];
        yield 'root ["sample"]' => ['["sample"]', '请求参数类型错误'];
        yield 'root [{}]' => ['[{}]', '请求参数类型错误'];
        yield 'username []' => ['{"username":[]', '请求参数类型错误:username'];
        yield 'username ["a"]' => ['{"username":["a"]', '请求参数类型错误:username'];
        yield 'username {}' => ['{"username":{}', '请求参数类型错误:username'];
        yield 'username [] then password' => ['{"username":[],"password":"x"', '请求参数类型错误:username'];
        yield 'username [1,' => ['{"username":[1,', '请求参数类型错误:username'];
        yield 'username [] closed' => ['{"username":[]}', '请求参数类型错误:username'];
        yield 'username {} closed' => ['{"username":{}}', '请求参数类型错误:username'];
        yield 'password [' => ['{"username":"a","password":[', '请求参数类型错误:password'];
        yield 'object unclosed' => ['{"username":"a"', null];
        yield 'brace only' => ['{', null];
    }

    #[DataProvider('javaContainerCases')]
    public function testMatchesJavaContainerOrder(string $body, ?string $message): void
    {
        try {
            JsonBody::bind(JsonBody::decode('application/json', $body), self::LOGIN);
            self::fail('应当失败');
        } catch (ServiceException $e) {
            self::assertNotNull($message, '应为语法错误，实际 ' . $e->errorMsg);
            self::assertSame(400, $e->errorCode);
            self::assertSame($message, $e->errorMsg);
        } catch (\RuntimeException $e) {
            self::assertNull($message, '应为类型错误，实际语法错误');
            self::assertSame('请求体不是合法的 JSON', $e->getMessage());
            self::assertInstanceOf(\JsonException::class, $e->getPrevious());
        }
    }

    public function testRecoverKeepsMembersBeforeError(): void
    {
        $error = new \RuntimeException('x');
        $object = IncompleteJsonObject::recover(' { "a" : "}" , "b":[1,{"c":"]"}], "id":12345678901234567890 ,"d":{"e"', $error);

        self::assertNotNull($object);
        self::assertSame(['a', 'b', 'id'], array_keys($object->members()));
        self::assertSame('}', $object->members()['a']);
        self::assertInstanceOf(JsonBigInteger::class, $object->members()['id']);
        self::assertSame('d', $object->pending()[0] ?? null);
        self::assertInstanceOf(\stdClass::class, $object->pending()[1]);
        self::assertSame($error, $object->error());
    }

    public function testRecoverStopsAtBrokenScalarOrName(): void
    {
        $error = new \RuntimeException('x');
        $cases = [
            '{"a":1,"b":tru' => ['a' => 1],
            '{"a":1,b' => ['a' => 1],
            '{"a":1 "b":2' => ['a' => 1],
            '{"a":1,"b"' => ['a' => 1],
            '{"a":"x' => [],
            '{"a":[1,"b":2}' => [],
        ];
        foreach ($cases as $body => $members) {
            $object = IncompleteJsonObject::recover($body, $error);
            self::assertNotNull($object, $body);
            self::assertSame($members, $object->members(), $body);
            self::assertSame(str_contains($body, '[') ? ['a', []] : null, $object->pending(), $body);
        }
    }

    public function testRecoverReturnsNullWhenErrorIsNotInRootMembers(): void
    {
        $error = new \RuntimeException('x');
        self::assertNull(IncompleteJsonObject::recover('[1', $error));
        self::assertNull(IncompleteJsonObject::recover('"x', $error));
        self::assertNull(IncompleteJsonObject::recover('{}', $error));
        self::assertNull(IncompleteJsonObject::recover('{"a":1}', $error));
    }

    public function testMembersConvertBeforePendingInDocumentOrder(): void
    {
        // 已读出的成员先于 pending 转换：age 的转换错误与完整请求体相同，不报 tags 的类型错误，也不报语法错误
        $types = ['tags' => 'longs', 'age' => 'int', 'name' => 'string'];
        self::assertSame(
            self::bindError('{"name":"n","age":"abc","tags":[]}', $types),
            self::bindError('{"name":"n","age":"abc","tags":{', $types),
        );
        self::assertSame('400 请求参数类型错误:tags', self::bindError('{"name":"n","age":"1","tags":{', $types));
    }

    /**
     * @param array<string, string> $types
     */
    private static function bindError(string $body, array $types): string
    {
        try {
            JsonBody::bind(JsonBody::decode('application/json', $body), $types);
        } catch (ServiceException $e) {
            return $e->errorCode . ' ' . $e->errorMsg;
        }

        throw new \LogicException('应当失败：' . $body);
    }

    public function testPendingAcceptedByTargetTypeReportsSyntaxError(): void
    {
        foreach ([['{"tags":[', 'longs'], ['{"tags":["a",', 'strings'], ['{"extra":[', 'string'], ['{"tags":{', 'map'], ['{"tags":[', 'raw']] as [$body, $type]) {
            try {
                JsonBody::bind(JsonBody::decode('application/json', $body), ['tags' => $type]);
                self::fail('应当失败：' . $body);
            } catch (ServiceException $e) {
                self::fail($body . ' 应为语法错误，实际 ' . $e->errorMsg);
            } catch (\RuntimeException $e) {
                self::assertSame('请求体不是合法的 JSON', $e->getMessage(), $body);
            }
        }
    }

    public function testPropertyAccessThrowsSyntaxError(): void
    {
        $object = JsonBody::decode('application/json', '{"a":"1","b":');
        self::assertInstanceOf(IncompleteJsonObject::class, $object);
        foreach ([
            static fn() => $object->a,
            static fn() => isset($object->a),
            static function () use ($object): void {
                $object->a = 1;
            },
            static function () use ($object): void {
                unset($object->a);
            },
        ] as $access) {
            try {
                $access();
                self::fail('应当失败');
            } catch (\RuntimeException $e) {
                self::assertSame('请求体不是合法的 JSON', $e->getMessage());
            }
        }
    }

    public function testCodegenUpdateConvertsMembersInDocumentOrder(): void
    {
        $cases = [
            '{"columns":{' => '请求参数类型错误:columns',
            '{"table":[],"columns":' => '请求参数类型错误:table',
            '{"columns":[1],"table":' => '请求参数类型错误:columns[0]',
            '{"table":{},"columns":[' => null,
        ];
        foreach ($cases as $body => $message) {
            try {
                CodegenUpdateReqVO::fromJson(JsonBody::decode('application/json', $body));
                self::fail('应当失败：' . $body);
            } catch (ServiceException $e) {
                self::assertSame($message, $e->errorMsg, $body);
            } catch (\RuntimeException $e) {
                self::assertNull($message, $body . ' 应为类型错误，实际语法错误');
                self::assertSame('请求体不是合法的 JSON', $e->getMessage(), $body);
            }
        }
    }
}
