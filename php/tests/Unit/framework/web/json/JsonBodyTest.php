<?php

declare(strict_types=1);

namespace tests\Unit\framework\web\json;

use app\framework\common\exception\ServiceException;
use app\framework\web\json\JsonBody;
use app\framework\web\Validation;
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

    public function testNoContentTypeAndNoBodyIsMissingBody(): void
    {
        // Spring：noContentType && !message.hasBody() 时按请求体缺失，不报 415；有请求体时仍按 octet-stream 报 415
        $this->expectExceptionObject(ServiceException::typeMismatch(' request body 缺失'));

        JsonBody::decode('', '');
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

        JsonBody::bind(JsonBody::decode('application/json', '{"a":'), ['a' => 'string']);
    }

    public function testTrailingContentAfterRootIgnored(): void
    {
        // Jackson 默认不开 FAIL_ON_TRAILING_TOKENS：根对象之后的内容不解析
        $object = JsonBody::decode('application/json', ' {"a":"}{\\"","b":[1,{"c":"]"}]} trailing garbage {');
        self::assertSame('}{"', $object->a);
        self::assertSame('{"x":1}', JsonBody::firstRootValue('{"x":1}}'));
        self::assertSame('[1,[2]]', JsonBody::firstRootValue('[1,[2]] ['));
        self::assertSame('{"a":"\\\\"}', JsonBody::firstRootValue('{"a":"\\\\"}x'));
        // 没有配对完整时原样交给 json_decode；标量根值截到第一个记号
        self::assertSame('{"a":', JsonBody::firstRootValue('{"a":'));
        self::assertSame('1', JsonBody::firstRootValue('1 x'));
        self::assertSame('7x', JsonBody::firstRootValue('7x'));
        self::assertSame(' "a\\"b"', JsonBody::firstRootValue(' "a\\"b" {}'));
        self::assertSame('true', JsonBody::firstRootValue('true{}'));
        self::assertSame('truex', JsonBody::firstRootValue('truex'));
    }

    /**
     * Jackson 2.21.4 实跑的根值判定（tests/fixtures/framework/web/jackson_root/root_probe.tsv）。
     *
     * @return iterable<string, array{string, string}>
     */
    public static function jacksonRootCases(): iterable
    {
        $lines = file(__DIR__ . '/../../../../fixtures/framework/web/jackson_root/root_probe.tsv', FILE_IGNORE_NEW_LINES);
        self::assertIsArray($lines);
        $seen = [];
        foreach ($lines as $line) {
            if ($line === '' || str_starts_with($line, '#')) {
                continue;
            }
            [$input, $class] = explode("\t", $line, 2);
            $key = $input . (isset($seen[$input]) ? ' #' . count($seen) : '');
            $seen[$input] = true;
            yield $key => [stripcslashes($input), $class];
        }
    }

    #[DataProvider('jacksonRootCases')]
    public function testRootValueMatchesJackson(string $body, string $class): void
    {
        try {
            $object = JsonBody::decode('application/json', $body);
            $actual = 'OBJECT';
            self::assertInstanceOf(\stdClass::class, $object);
        } catch (ServiceException $e) {
            self::assertSame(400, $e->errorCode);
            $actual = match ($e->errorMsg) {
                '请求参数类型错误: request body 缺失' => 'NULL',
                '请求参数类型错误' => 'MISMATCH',
                '请求参数类型错误:' => 'INVALID_FORMAT',
                default => 'ServiceException ' . $e->errorMsg,
            };
        } catch (\RuntimeException $e) {
            self::assertSame('请求体不是合法的 JSON', $e->getMessage());
            $actual = 'PARSE';
        }
        self::assertSame($class, $actual);
    }

    public function testFirstConversionErrorFollowsDocumentOrder(): void
    {
        // Java 9be291b8 MockMvc（独立验收 f12cbfe）：报请求体里第一个转换错误，与 VO 的字段声明顺序无关
        $types = ['username' => 'string', 'password' => 'string'];
        foreach (['{"username":["user"],"password":{"value":"example"}}' => 'username', '{"password":{"value":"example"},"username":["user"]}' => 'password'] as $body => $field) {
            try {
                JsonBody::bind(JsonBody::decode('application/json', $body), $types);
                self::fail('应当失败：' . $body);
            } catch (ServiceException $e) {
                self::assertSame('请求参数类型错误:' . $field, $e->errorMsg, $body);
            }
        }
        self::assertSame(['username' => 'u', 'password' => null], JsonBody::bind(JsonBody::decode('application/json', '{"x":1,"username":"u"}'), $types));
    }

    /**
     * JsonBody::bind 与 CodegenUpdateReqVO 共用的成员契约（JsonBody::eachMember，复核 f12cbfe）：同一组请求体在两条路径上
     * 按文档顺序报第一个错误；残缺请求体先转换出错前的成员，再判定正在读的容器，都通过时报原语法错误。
     */
    public function testBindAndCodegenShareMemberContract(): void
    {
        // 期望：类型错误的字段名，或 PARSE（原语法错误）。bind 的 a、b 是 String（不收对象、数组）；codegen 的 table 收对象、
        // columns 收数组
        $paths = [
            'bind' => [
                static fn(\stdClass $body): mixed => JsonBody::bind($body, ['a' => 'string', 'b' => 'string']),
                ['{"b":[1],"a":{}}' => 'b', '{"a":{},"b":[1]}' => 'a', '{"a":{},"b":[' => 'a', '{"x":1,"b":[' => 'b', '{"x":1,"y":[' => 'PARSE'],
            ],
            'codegen' => [
                static fn(\stdClass $body): mixed => \app\infra\codegen\CodegenUpdateReqVO::fromJson($body),
                ['{"columns":{},"table":[]}' => 'columns', '{"table":[],"columns":{}}' => 'table', '{"table":[],"columns":{' => 'table',
                    '{"x":1,"table":[' => 'table', '{"x":1,"y":[' => 'PARSE', '{"x":1,"columns":[' => 'PARSE'],
            ],
        ];
        foreach ($paths as $path => [$bind, $cases]) {
            foreach ($cases as $body => $want) {
                try {
                    $bind(JsonBody::decode('application/json', $body));
                    self::fail($path . ' 应当失败：' . $body);
                } catch (ServiceException $e) {
                    self::assertSame('请求参数类型错误:' . $want, $e->errorMsg, $path . ' ' . $body);
                } catch (\RuntimeException $e) {
                    self::assertSame('PARSE', $want, $path . ' ' . $body . ' ' . $e->getMessage());
                    self::assertSame('请求体不是合法的 JSON', $e->getMessage());
                }
            }
        }
    }

    public function testDecodeWithoutRecoveryThrowsSyntaxError(): void
    {
        $this->expectException(\RuntimeException::class);
        $this->expectExceptionMessage('请求体不是合法的 JSON');

        JsonBody::decode('application/json', '{"a":1,"b":[', false);
    }

    public function testBomAndLastDuplicateWins(): void
    {
        $object = JsonBody::decode('application/json', "\xEF\xBB\xBF" . '{"a":"1","a":"2"}');

        self::assertSame(['a' => '2', 'b' => null], JsonBody::bind($object, ['a' => 'string', 'b' => 'string']));
    }

    /**
     * 根对象的同名成员逐次绑定、数字成员原文、超长数字（Jackson 2.21.4 实跑，共用 E2E test_client_json_duplicate_keys_and_order）。
     */
    public function testRootMembersBindInDocumentOrderWithDuplicates(): void
    {
        $types = ['name' => 'string', 'status' => 'int', 'seconds' => 'int'];
        $bind = static fn(string $body): array => JsonBody::bind(JsonBody::decode('application/json', $body), $types);
        $error = static function (string $body) use ($bind): string {
            try {
                $bind($body);
            } catch (ServiceException $e) {
                return $e->errorMsg;
            } catch (\RuntimeException) {
                return 'SYSTEM';
            }

            return 'OK';
        };
        self::assertSame('请求参数类型错误:x', $error('{"name":"n","status":"x","seconds":1,"status":0}'));
        self::assertSame('请求参数类型错误:y', $error('{"name":"n","status":0,"seconds":1,"status":"y"}'));
        self::assertSame('请求参数类型错误:z', $error('{"name":12,"seconds":"z","seconds":1800,"status":0}'));
        self::assertSame('请求参数类型错误:b', $error('{"status":"b","seconds":"a"}'));
        self::assertSame('请求参数类型错误:a', $error('{"seconds":"a","status":"b"}'));
        $digits = str_repeat('1', 1001);
        self::assertSame('SYSTEM', $error('{"status":0,"other":' . $digits . '}'));
        self::assertSame('请求参数类型错误:c', $error('{"status":"c","other":' . $digits . ',"seconds":1}'));
        self::assertSame('SYSTEM', $error('{"other":[{"n":' . $digits . '}],"status":"c"}'));
        // 字符串里的长数字与 1000 位的整数、带负号的 1000 位整数都不超限
        self::assertSame('OK', $error('{"other":"' . $digits . '","x":' . str_repeat('1', 1000) . ',"y":-' . str_repeat('1', 1000) . '}'));
        self::assertSame(
            ['name' => '-9223372036854775809.50', 'status' => 0, 'seconds' => 1800],
            $bind('{"name":-9223372036854775809.50,"status":"1","status":0,"seconds":1800} 之后不读 {'),
        );
        self::assertSame(['name' => '1.0E+25', 'status' => null, 'seconds' => null], $bind('{"name":1.0E+25}'));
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

    public function testStringList(): void
    {
        // null 成员保持 null（Jackson），与空串区分
        self::assertSame(['a', null, '', '1'], JsonBody::convert('w', 'strings', ['a', null, '', 1]));
        self::assertSame([], JsonBody::convert('w', 'strings', []));
        // 空串与只含不大于 U+0020 字符的字符串：强制转换失败，值为空串（Java 9be291b8 实跑）
        foreach (['', " \t\x01"] as $blank) {
            try {
                JsonBody::convert('w', 'strings', $blank);
                self::fail('应当失败');
            } catch (ServiceException $e) {
                self::assertSame([400, '请求参数类型错误:'], [$e->errorCode, $e->errorMsg]);
            }
        }
        $this->expectExceptionObject(ServiceException::typeMismatch('w'));
        JsonBody::convert('w', 'strings', 'a');
    }

    public function testDateTime(): void
    {
        $previous = date_default_timezone_get();
        date_default_timezone_set('Asia/Shanghai');
        try {
            $format = static fn(mixed $value): ?string => ($time = JsonBody::convert('t', 'datetime', $value)) instanceof \DateTimeImmutable
                ? $time->format('Y-m-d H:i:s.v e')
                : null;
            // 毫秒时间戳（数字或数字串）按系统时区
            self::assertSame('2099-01-01 08:00:00.000 Asia/Shanghai', $format(4070908800000));
            self::assertSame('2099-01-01 08:00:00.123 Asia/Shanghai', $format(' 4070908800123 '));
            self::assertSame('1970-01-01 07:59:59.999 Asia/Shanghai', $format(-1));
            self::assertSame('2026-12-06 10:20:30.000 Asia/Shanghai', $format('2026-12-06 10:20:30'));
            self::assertSame('2026-12-06 10:20:30.500 Asia/Shanghai', $format('2026-12-06T10:20:30.5'));
            self::assertSame('2026-12-06 00:00:00.000 Asia/Shanghai', $format('2026-12-06'));
            self::assertNull($format('  '));
        } finally {
            date_default_timezone_set($previous);
        }
        $this->expectException(\RuntimeException::class);
        JsonBody::convert('t', 'datetime', '2026-13-01');
    }

    /**
     * ISO_DATE_TIME.parseBest(Instant, LocalDateTime)：带偏移的换算到系统时区（Asia/Shanghai），不带偏移的是墙上时间。
     *
     * @return iterable<string, array{string, string}>
     */
    public static function isoDateTimes(): iterable
    {
        yield '只到分' => ['2026-12-06T10:20', '2026-12-06 10:20:00.000'];
        yield '只到分 + Z' => ['2026-12-06T10:20Z', '2026-12-06 18:20:00.000'];
        yield '只到分 + 偏移' => ['2026-12-06T10:20+08:00', '2026-12-06 10:20:00.000'];
        yield '纳秒 + Z' => ['2026-12-06T10:20:30.123456789Z', '2026-12-06 18:20:30.123'];
        // 超过微秒按微秒四舍五入，可进到下一秒、下一天（PostgreSQL 租户过期时间与 Java 实测对照，php/AGENTS.md 第 13 节）
        yield '纳秒进位到下一秒 + Z' => ['2099-01-01T02:20:30.999999900Z', '2099-01-01 10:20:31.000'];
        yield '纳秒进位到下一天' => ['2026-12-31T23:59:59.9999995', '2027-01-01 00:00:00.000'];
        yield '一位小数 + 偏移' => ['2026-12-06T10:20:30.1+05:30', '2026-12-06 12:50:30.100'];
        yield '六位小数 + 负偏移' => ['2026-12-06T10:20:30.654321-03:00', '2026-12-06 21:20:30.654'];
        yield '偏移带秒' => ['2026-12-06T10:20:30+05:30:15', '2026-12-06 12:50:15.000'];
        yield '偏移 + 区域（以偏移为准）' => ['2026-12-06T10:20:30-03:00[America/Sao_Paulo]', '2026-12-06 21:20:30.000'];
        yield 'Z + 区域' => ['2026-12-06T10:20:30Z[UTC]', '2026-12-06 18:20:30.000'];
        yield '跨日' => ['2026-12-31T20:00:00-08:00', '2027-01-01 12:00:00.000'];
        yield '首尾空白（String#trim）' => ["\t 2026-12-06T10:20:30 \n", '2026-12-06 10:20:30.000'];
        // JDK 25 实测：parseCaseInsensitive 延续到偏移，小写 z 也认
        yield '小写 z' => ['2026-12-06T10:20:30z', '2026-12-06 18:20:30.000'];
        // 区域名里的大写 T 让文本进 ISO 分支（Java text.contains("T")），格式器再把小写 t 当分隔符（评审 N2-01 的验收项）
        yield '小写 t + 区域名带大写 T' => ['2026-12-06t10:20:30+09:00[Asia/Tokyo]', '2026-12-06 09:20:30.000'];
    }

    /**
     * 只有小写 t、没有大写 T 的文本：Java 反序列化器的分支条件是 text.contains("T")，这些文本走 Hutool DateUtil.parse，
     * 抛 DateException（评审 N2-01 用 hutool 5.8.48 探针实跑），按系统异常。
     *
     * @return iterable<string, array{string}>
     */
    public static function lowercaseTOnly(): iterable
    {
        yield '小写 t' => ['2026-12-06t10:20:30'];
        yield '小写 t + 小写 z' => ['2026-12-06t10:20:30z'];
        yield '小写 t 只到分' => ['2026-12-06t10:20'];
    }

    #[DataProvider('lowercaseTOnly')]
    public function testLowercaseTOnlyIsNotIsoBranch(string $text): void
    {
        $this->expectException(\RuntimeException::class);
        $this->expectExceptionMessage('字段 t 的日期时间无法解析');

        JsonBody::convert('t', 'datetime', $text);
    }

    #[DataProvider('isoDateTimes')]
    public function testIsoDateTime(string $text, string $expected): void
    {
        $previous = date_default_timezone_get();
        date_default_timezone_set('Asia/Shanghai');
        try {
            $time = JsonBody::convert('t', 'datetime', $text);
            self::assertInstanceOf(\DateTimeImmutable::class, $time);
            self::assertSame($expected . ' Asia/Shanghai', $time->format('Y-m-d H:i:s.v e'));
        } finally {
            date_default_timezone_set($previous);
        }
    }

    /**
     * Java ISO_DATE_TIME（STRICT）不接受的写法：反序列化器抛 DateTimeParseException，按系统异常。
     *
     * @return iterable<string, array{string}>
     */
    public static function badIsoDateTimes(): iterable
    {
        yield '偏移只有小时' => ['2026-12-06T10:20+08'];
        yield '偏移没有冒号' => ['2026-12-06T10:20+0800'];
        yield '偏移超过 18 小时' => ['2026-12-06T10:20+19:00'];
        yield '不存在的日期' => ['2026-02-30T10:20'];
        yield '24 点' => ['2026-12-06T24:00'];
        yield '60 秒' => ['2026-12-06T10:20:60'];
        yield '小数超过 9 位' => ['2026-12-06T10:20:30.1234567890'];
        yield '没有偏移只有区域' => ['2026-12-06T10:20[Asia/Shanghai]'];
        yield '未知区域' => ['2026-12-06T10:20+08:00[Mars/Base]'];
        yield '区域大小写不符' => ['2026-12-06T10:20+08:00[asia/shanghai]'];
        yield '只有日期加 T' => ['2026-12-06T'];
        // JDK 25 实测：区域名前切回 parseCaseSensitive
        yield '小写 z + 小写区域' => ['2026-12-06T10:20:30z[utc]'];
    }

    #[DataProvider('badIsoDateTimes')]
    public function testBadIsoDateTimeIsSystemError(string $text): void
    {
        $this->expectException(\RuntimeException::class);
        $this->expectExceptionMessage('ISO 日期时间无法解析');

        JsonBody::convert('t', 'datetime', $text);
    }

    public function testHutoolBlankDateTimeIsNull(): void
    {
        // StrUtil.isBlank：全角空格、不换行空格、BOM、韩文填充符等都算空白，读成 null（随后 @NotNull 报 400）
        foreach (["\u{3000}", "\u{00A0}\t", "\u{FEFF}", "\u{3164}\u{2800}", "\u{2007}\u{202F}", '', ' '] as $blank) {
            self::assertNull(JsonBody::convert('t', 'datetime', $blank), bin2hex($blank));
        }
    }

    public function testInvalidUtf8IsNotHutoolBlank(): void
    {
        // 非法 UTF-8：Java 侧解码成 U+FFFD，不是空白；PHP 正则匹配失败时同样按非空白
        self::assertFalse(Validation::isHutoolBlank("\xFF"));
        self::assertFalse(Validation::isHutoolBlank(" \xC3\x28 "));
        self::assertTrue(Validation::isHutoolBlank(" \u{3000}\t"));
    }
}
