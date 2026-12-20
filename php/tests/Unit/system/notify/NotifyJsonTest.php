<?php

declare(strict_types=1);

namespace tests\Unit\system\notify;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\Params;
use app\framework\web\json\Json;
use app\framework\web\json\JsonBody;
use app\framework\web\json\RawJson;
use app\system\notify\NotifyJson;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * 站内信发送各步与 Java 实跑对照。夹具 `tests/fixtures/system/notify/send_probe.jsonl` 由 Go
 * `go/internal/system/notify/probe_test.go`（NotifyProbe 生成：Jackson 2.21.4、hutool-all 5.8.48、JDK 17）逐条转写：
 * 请求体里 templateParams 的读取与报错、模板内容的参数名、参数缺失校验、StrUtil.format 的结果、写库的 JSON 与读回后
 * 响应的 JSON。knownDouble 的用例（Jackson 把 1e23 读成 9.999999999999999E22，PHP 精确读成 1.0E23）只比参数名与缺失。
 */
final class NotifyJsonTest extends TestCase
{
    /**
     * @return iterable<string, array{array<string, mixed>}>
     */
    public static function probeCases(): iterable
    {
        $lines = file(__DIR__ . '/../../../fixtures/system/notify/send_probe.jsonl', FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        foreach ($lines as $index => $line) {
            $case = json_decode($line, true, 512, JSON_THROW_ON_ERROR);
            assert(is_array($case));
            yield '#' . $index . ' ' . $case['body'] => [$case];
        }
    }

    /**
     * @param array<string, mixed> $case
     */
    #[DataProvider('probeCases')]
    public function testSendMatchesJava(array $case): void
    {
        self::assertSame($case['params'], NotifyJson::parseTemplateContentParams($case['content']));
        try {
            $params = JsonBody::bind(JsonBody::decode('application/json', $case['body']), ['templateParams' => 'map'])['templateParams'];
        } catch (ServiceException $e) {
            self::assertSame($case['result'], $e->errorMsg);

            return;
        }
        self::assertContains($case['result'], ['ok', 'null']);
        if ($case['result'] === 'null') {
            self::assertNull($params);

            return;
        }
        self::assertInstanceOf(\stdClass::class, $params);
        $values = get_object_vars($params);
        $missing = '';
        foreach ($case['params'] as $key) {
            if (($values[$key] ?? null) === null) {
                $missing = $key;
                break;
            }
        }
        self::assertSame($case['missing'], $missing);
        if ($case['knownDouble']) {
            return;
        }
        self::assertSame($case['formatted'], NotifyJson::formatContent($case['content'], $params));
        $stored = NotifyJson::write($params);
        self::assertSame($case['stored'], $stored);
        $readBack = NotifyJson::decodeTemplateParams($stored);
        self::assertSame($case['response'], NotifyJson::write($readBack));
    }

    /**
     * params 列按 Jackson List<String> 读取（Go TestParamsColumn）：数字取原文、布尔转文本、null 保留，对象与数组报错；
     * 空白按 Character.isWhitespace（U+001C 算空白，U+00A0 不算）；第一个根值之后的文本与第二个根值忽略。
     */
    public function testParamsColumn(): void
    {
        $text = NotifyJson::encodeParams(['a', 'b"c', " \t"]);
        self::assertSame('["a","b\"c"," \t"]', $text);
        self::assertSame('[]', NotifyJson::encodeParams([]));
        $cases = [
            [$text, '["a","b\"c"," \t"]'],
            ['[1,true,null]', '["1","true",null]'],
            ['[1.0,false,"x"]', '["1.0","false","x"]'],
            [' [ 1E5 , -0 ,12345678901234567890] ', '["1E5","-0","12345678901234567890"]'],
            ['[]', '[]'],
            ['null', 'null'],
            ['', 'null'],
            ["  \t\n", 'null'],
            ["\u{1C}", 'null'],
            ['[{}]', 'error'],
            ['[[1]]', 'error'],
            ['{"a":1}', 'error'],
            ["\u{A0}", 'error'],
            ['["a"] ignored', '["a"]'],
            ['["a"] ["b"]', '["a"]'],
            ['[7, true, null] trailing', '["7","true",null]'],
            ['[1.50]{', '["1.50"]'],
            ['null x', 'null'],
            ['[{}] ["a"]', 'error'],
            ['[01]', 'error'],
            ['["a",]', 'error'],
        ];
        foreach ($cases as [$column, $expected]) {
            try {
                $got = NotifyJson::write(NotifyJson::decodeParams($column));
            } catch (\UnexpectedValueException|\JsonException) {
                $got = 'error';
            }
            self::assertSame($expected, $got, $column);
        }
    }

    public function testTemplateParamsColumn(): void
    {
        self::assertNull(NotifyJson::decodeTemplateParams(null));
        self::assertNull(NotifyJson::decodeTemplateParams(" \u{1C}"));
        self::assertNull(NotifyJson::decodeTemplateParams('null'));
        self::assertSame('{"a":1,"a\\u0000":"x"}', NotifyJson::write(NotifyJson::decodeTemplateParams('{"a":1,"a\u0000":"x"} tail')));
        // 重复的键：位置不变、取最后的值
        self::assertSame('{"a":2,"b":1}', NotifyJson::write(NotifyJson::decodeTemplateParams('{"a":1,"b":1,"a":2}')));
        $this->expectException(\UnexpectedValueException::class);
        NotifyJson::decodeTemplateParams('[1]');
    }

    /**
     * 响应里嵌入原样 JSON：与普通字段一起编码，字符串里的标记文本不受影响。
     */
    public function testRawJsonEmbedding(): void
    {
        $json = Json::encode(['a' => new RawJson('{"x":1.0E7}'), 'b' => "\u{E000}0\u{E000}", 'c' => [new RawJson('[1,"2"]')]]);
        self::assertSame('{"a":{"x":1.0E7},"b":"' . "\u{E000}0\u{E000}" . '","c":[[1,"2"]]}', $json);
    }

    /**
     * `@RequestParam(defaultValue = "10") Integer size`（Spring 6.2.19 实跑，同 Go DefaultInt）。
     */
    public function testIntOrDefault(): void
    {
        $size = static fn(string $query): int => Params::parse($query)->intOrDefault('size', 10);
        self::assertSame(10, $size(''));
        self::assertSame(10, $size('size='));
        self::assertSame(10, $size('size=%20'));
        self::assertSame(10, $size('size=&size=abc'));
        self::assertSame(2, $size('size=2&size=abc'));
        self::assertSame(-1, $size('size=-1'));
        $mismatch = "请求参数类型错误:Method parameter 'size': Failed to convert value of type '%s' to required type "
            . "'java.lang.Integer'; For input string: \"%s\"";
        foreach ([['size=abc', 'java.lang.String', 'abc'], ['size=%20&size=5', 'java.lang.String[]', ',5'], ['size=%09&size=%20', 'java.lang.String[]', ',']] as [$query, $type, $value]) {
            try {
                $size($query);
                self::fail($query);
            } catch (ServiceException $e) {
                self::assertSame(sprintf($mismatch, $type, $value), $e->errorMsg, $query);
            }
        }
    }
}
