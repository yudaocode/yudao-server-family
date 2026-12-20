<?php

declare(strict_types=1);

namespace tests\Unit\framework\apilog;

use app\framework\apilog\ApiException;
use app\framework\apilog\ApiRoute;
use app\framework\apilog\enums\OperateType;
use app\framework\apilog\JacksonSanitizer;
use app\framework\apilog\RequestParamMap;
use app\framework\apilog\SanitizeKeys;
use app\framework\apilog\StringUtils;
use app\framework\web\middleware\ApiAccessLog;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * API 日志的请求参数格式：期望值与 Go apilog 的 probe_test.go 相同（来自 JDK 17 + Jackson 2.21.4 实跑）。
 */
final class ApiLogFormatTest extends TestCase
{
    /**
     * @return iterable<string, array{0: string, 1: list<string>, 2: ?string}>
     */
    public static function sanitizeCases(): iterable
    {
        $cases = [
            ['', [], null],
            [' ', [], null],
            ['null', [], 'null'],
            ['1', [], '1'],
            ['"abc"', [], '"abc"'],
            ['{}', [], '{}'],
            ['{ "a" : 1 , "b" : [ 1 , 2 ] }', [], '{"a":1,"b":[1,2]}'],
            ['{"password":"p","name":"n"}', [], '{"name":"n"}'],
            ['{"user":{"token":"t","nested":[{"secret":"s","keep":1}]},"Password":"kept"}', [], '{"user":{"nested":[{"keep":1}]},"Password":"kept"}'],
            ['{"a":1}xyz', [], '{"a":1}'],
            ['{"a":1', [], null],
            ['{a:1}', [], null],
            ["{'a':1}", [], null],
            ['[1,2,]', [], null],
            ['{"a":1,}', [], null],
            ['{"a":1,"b":2,"a":3}', [], '{"a":3,"b":2}'],
            ['{"n":1.0}', [], '{"n":1.0}'],
            ['{"n":1.10}', [], '{"n":1.1}'],
            ['{"n":1e2}', [], '{"n":100.0}'],
            ['{"n":1E-5}', [], '{"n":1.0E-5}'],
            ['{"n":12345678.9}', [], '{"n":1.23456789E7}'],
            ['{"n":1234567.0}', [], '{"n":1234567.0}'],
            ['{"n":0.001}', [], '{"n":0.001}'],
            ['{"n":0.0001}', [], '{"n":1.0E-4}'],
            ['{"n":-0.0}', [], '{"n":-0.0}'],
            ['{"n":-0}', [], '{"n":0}'],
            ['{"n":1e400}', [], '{"n":"Infinity"}'],
            ['{"n":-1e400}', [], '{"n":"-Infinity"}'],
            ['{"n":4.9e-325}', [], '{"n":0.0}'],
            ['{"n":123456789012345678901234567890}', [], '{"n":123456789012345678901234567890}'],
            ['{"n":01}', [], null],
            ['{"n":+1}', [], null],
            ['{"n":.5}', [], null],
            ['{"n":1.}', [], null],
            ['{"n":NaN}', [], null],
            ['{"n":0.30000000000000004}', [], '{"n":0.30000000000000004}'],
            ['{"n":1e7}', [], '{"n":1.0E7}'],
            ['{"n":1.7976931348623157e308}', [], '{"n":1.7976931348623157E308}'],
            ['{"n":5e-324}', [], '{"n":4.9E-324}'],
            ['{"n":1e22}', [], '{"n":1.0E22}'],
            ['{"n":123e-20}', [], '{"n":1.23E-18}'],
            ['{"s":"中文\\u4e2d\/<>&\'"}', [], '{"s":"中文中/<>&\'"}'],
            ['{"s":"\u0000\u001f\u007f\b\f\n\r\t"}', [], "{\"s\":\"\\u0000\\u001F\x7f\\b\\f\\n\\r\\t\"}"],
            ['{"s":"😀"}', [], '{"s":"😀"}'],
            ['{"s":"\ud800"}', [], '{"s":"?"}'],
            ["{\"s\":\"\x01\"}", [], null],
            ["\xef\xbb\xbf{\"a\":1}", [], null],
            ["{\"a\":\"\xff\xfe\"}", [], "{\"a\":\"\u{FFFD}\u{FFFD}\"}"],
            ['{"a":null,"b":[null,{"token":1}]}', [], '{"a":null,"b":[null,{}]}'],
            ['[{"password":1},{"x":{"accessToken":2}}]', [], '[{},{"x":{}}]'],
            ['/* c */{"a":1}', [], null],
            ['{"a":1}//c', [], '{"a":1}'],
            ['{"a":True}', [], null],
            ['{"code":"c","x":{"code":1}}', ['code'], '{"x":{}}'],
        ];
        foreach ($cases as $index => $case) {
            yield $index . ' ' . $case[0] => $case;
        }
    }

    /**
     * @param list<string> $extra
     */
    #[DataProvider('sanitizeCases')]
    public function testSanitizeMatchesJackson(string $body, array $extra, ?string $expected): void
    {
        self::assertSame($expected, JacksonSanitizer::sanitize($body, $extra));
    }

    public function testLargeBodiesStayBounded(): void
    {
        // Jackson 的字符串上限 20,000,000 个码元：超过即解析失败（body 记 null），读到超限处就停
        self::assertNull(JacksonSanitizer::sanitize('{"a":"' . str_repeat('a', 20_000_001) . '"}', []));
        $array = '[' . implode(',', array_fill(0, 500_000, '{"token":1,"k":2}')) . ']';
        $sanitized = JacksonSanitizer::sanitize($array, []);
        self::assertSame(500_000 * 8 + 1, strlen((string) $sanitized));
        // 截断只展开开头一段
        $long = str_repeat('中', 4_000_000);
        self::assertSame(str_repeat('中', 7997) . '...', StringUtils::maxLength($long, 8000));
        self::assertSame(str_repeat('中', 3000), StringUtils::subPre($long, 3000));
    }

    public function testCommonResult(): void
    {
        self::assertSame([0, ''], ApiAccessLog::result('{"code":0,"data":null,"msg":""}'));
        self::assertSame([1002000000, '登录失败'], ApiAccessLog::result('{"code":1002000000,"data":null,"msg":"登录失败"}'));
        self::assertSame([0, ''], ApiAccessLog::result('<html>'));
        self::assertSame([0, ''], ApiAccessLog::result(''));
        $big = '{"code":0,"data":"' . str_repeat('x', 100_000) . '","msg":""}';
        self::assertSame([0, ''], ApiAccessLog::result($big));
        $bigError = '{"code":500,"data":"' . str_repeat('x', 100_000) . '","msg":"系统\"异常"}';
        self::assertSame([500, '系统"异常'], ApiAccessLog::result($bigError));
    }

    public function testDoubleString(): void
    {
        foreach ([[1.0, '1.0'], [1.0E7, '1.0E7'], [9999999.0, '9999999.0'], [0.001, '0.001'], [1.0E-4, '1.0E-4'], [-0.0, '-0.0'], [100.5, '100.5']] as [$value, $text]) {
            self::assertSame($text, StringUtils::doubleString($value));
        }
    }

    public function testMaxLengthCountsUtf16Units(): void
    {
        // StrUtils.maxLength：超过 max - 3 个码元就截到 max - 3 再接 `...`
        self::assertSame('abc', StringUtils::maxLength('abc', 6));
        self::assertSame('abc...', StringUtils::maxLength('abcd', 6));
        self::assertSame('ab...', StringUtils::maxLength('abcdef', 5));
        // 😀 占两个 UTF-16 码元：截在它的中间时，落单的高代理项按 Java 写库时的 `?`
        self::assertSame('a?...', StringUtils::maxLength('a😀bcdef', 5));
        self::assertSame('😀...', StringUtils::maxLength('😀😀😀', 5));
    }

    public function testRequestParamsHashMapOrder(): void
    {
        $access = self::accessParams(...);
        self::assertSame('{"query":null,"body":null}', $access([]));
        self::assertSame('{"query":"{}","body":null}', $access(['token' => ['t']]));
        self::assertSame('{"query":"{\"pageNo\":\"1\",\"name\":\"x\",\"pageSize\":\"10\"}","body":null}', $access(['pageNo' => ['1'], 'pageSize' => ['10'], 'name' => ['x']]));
        self::assertSame('{"query":"{\"ids\":\"1,2,\"}","body":null}', $access(['ids' => ['1', '2', '']]));
        self::assertSame('{"query":"{\"BB\":\"1\",\"Aa\":\"2\"}","body":null}', $access(['BB' => ['1'], 'Aa' => ['2']]));
        self::assertSame('{"query":"{\"grant_type\":\"x\"}","body":null}', $access(['grant_type' => ['x'], 'code' => ['abc']], '', ['code']));
        self::assertSame('{"query":"{\"id\":\"1\"}","body":null}', $access(['id' => ['1']], 'not json'));
        $escaped = <<<'JSON'
            {"query":"{\"x\":\"a\\\"b\\\\c\\n\"}","body":"{\"n\":1}"}
            JSON;
        self::assertSame($escaped, $access(['x' => ["a\"b\\c\n"]], '{"password":"p","n":1}'));
        // 扩容到 32 个桶后的顺序（20 个参数）
        $many = [];
        for ($i = 0; $i < 20; ++$i) {
            $many['k' . $i] = [(string) $i];
        }
        $order = array_keys(json_decode((string) json_decode($access($many), true)['query'], true));
        self::assertSame(['k0', 'k1', 'k2', 'k3', 'k4', 'k5', 'k11', 'k6', 'k10', 'k7', 'k13', 'k8', 'k12', 'k9', 'k15', 'k14', 'k17', 'k16', 'k19', 'k18'], $order);

        $error = RequestParamMap::of(['b' => ['1'], 'a' => ['2'], 'token' => ['t']])->errorRequestParams('{"a":1}', []);
        self::assertSame('{"query":{"a":"2","b":"1"},"body":"{\"a\":1}"}', $error);
        self::assertSame('{"query":{},"body":null}', RequestParamMap::of([])->errorRequestParams('', []));
    }

    public function testRouteMetadata(): void
    {
        $route = ApiRoute::lookup('GET', '/admin-api/system/auth/get-permission-info');
        self::assertNotNull($route);
        self::assertSame(['管理后台 - 认证', '获取登录用户的权限信息'], [$route->module, $route->name]);
        self::assertSame(OperateType::GET, $route->operateTypeOf('GET'));
        // HEAD 由 GET 映射处理，操作类型按请求方法推断为 OTHER
        $head = ApiRoute::lookup('HEAD', '/admin-api/system/auth/get-permission-info');
        self::assertNotNull($head);
        self::assertSame(OperateType::OTHER, $head->operateTypeOf('HEAD'));
        self::assertNull(ApiRoute::lookup('GET', '/admin-api/system/none'));

        // 参数配置的创建与修改另删 value（有意差异），查询接口不受影响
        foreach ([['POST', '/admin-api/infra/config/create'], ['PUT', '/admin-api/infra/config/update']] as [$method, $path]) {
            $config = ApiRoute::lookup($method, $path);
            self::assertNotNull($config);
            self::assertSame(['value'], $config->sanitizeKeys);
            self::assertSame(
                '{"query":null,"body":"{\"key\":\"k\",\"nested\":{}}"}',
                RequestParamMap::of([])->accessRequestParams('{"key":"k","value":"v","nested":{"value":1}}', $config->sanitizeKeys),
            );
            self::assertContains('value', SanitizeKeys::family($method, $path));
        }
        self::assertSame([], ApiRoute::lookup('GET', '/admin-api/infra/config/get')?->sanitizeKeys);
        self::assertContains('code', SanitizeKeys::family('POST', '/admin-api/system/auth/sms-login'));
        self::assertContains('socialCode', SanitizeKeys::family('POST', '/admin-api/system/auth/login'));
    }

    public function testExceptionColumns(): void
    {
        $exception = ApiException::of(self::nested());
        self::assertSame(\RuntimeException::class, $exception->name);
        self::assertSame('RuntimeException: outer', $exception->message);
        self::assertSame('LogicException: inner', $exception->rootCauseMessage);
        self::assertSame(self::class, $exception->className);
        self::assertSame('nested', $exception->methodName);
        self::assertSame('ApiLogFormatTest.php', $exception->fileName);
        self::assertGreaterThan(0, $exception->lineNumber);
        self::assertStringStartsWith("RuntimeException: outer\n\tat " . self::class . '.nested(ApiLogFormatTest.php:', $exception->stackTrace);
        self::assertStringNotContainsString('/app/', $exception->stackTrace);

        $long = ApiException::of(new \RuntimeException(str_repeat('x', 5000)));
        self::assertSame(3000, strlen($long->stackTrace));
    }

    /**
     * @param array<string, list<string>> $params
     * @param list<string> $extra
     */
    private static function accessParams(array $params, string $body = '', array $extra = []): string
    {
        return RequestParamMap::of($params)->accessRequestParams($body, $extra);
    }

    private static function nested(): \RuntimeException
    {
        return new \RuntimeException('outer', 0, new \LogicException('inner'));
    }
}
