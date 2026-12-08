<?php

declare(strict_types=1);

namespace tests\Unit\system\sms;

use app\system\notify\NotifyJson;
use app\system\sms\client\BigDec;
use app\system\sms\client\HutoolJson;
use app\system\sms\client\JavaError;
use app\system\sms\client\JavaLang;
use app\system\sms\client\JavaMaps;
use app\system\sms\client\JVal;
use app\system\sms\client\QiniuSmsClient;
use PHPUnit\Framework\TestCase;

/**
 * 渠道客户端用到的 Hutool / JDK 行为与 Java 实跑对照。夹具 `tests/fixtures/system/sms/hutool_probe.tsv` 由 Go
 * `go/internal/system/sms/javamap_test.go` 的 probeData（HutoolProbe：hutool-all 5.8.48、JDK 17）逐行转写，
 * 字段里 `\\` 为反斜杠、`\uXXXX`、`\UXXXXXXXX` 为字符；比对范围与 Go 相同（Go 跳过的宽松写法这里也跳过）。
 */
final class HutoolProbeTest extends TestCase
{
    /** @var array<string, list<list<string>>>|null */
    private static ?array $probe = null;

    /**
     * @return list<list<string>>
     */
    private static function lines(string $tag): array
    {
        if (self::$probe === null) {
            self::$probe = [];
            $rows = file(__DIR__ . '/../../../fixtures/system/sms/hutool_probe.tsv', FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
            self::assertIsArray($rows);
            foreach ($rows as $row) {
                $parts = explode("\t", $row);
                if (count($parts) < 2) {
                    continue;
                }
                self::$probe[$parts[0]][] = array_map(self::unescape(...), array_slice($parts, 1));
            }
        }

        return self::$probe[$tag] ?? [];
    }

    private static function unescape(string $text): string
    {
        return (string) preg_replace_callback(
            '/\\\\(\\\\|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})/',
            static fn(array $m): string => $m[1] === '\\' ? '\\' : (string) mb_chr((int) hexdec(substr($m[1], 1)), 'UTF-8'),
            $text,
        );
    }

    private static function probeValue(string $valueText): JVal
    {
        $value = HutoolJson::parse('{"v":' . $valueText . '}', false)->get('v');
        self::assertNotNull($value);

        return $value;
    }

    private static function nullable(?string $value): string
    {
        return $value ?? '<null>';
    }

    /**
     * LocalDateTime#toString。
     */
    public static function localDateTimeString(\DateTimeImmutable $time): string
    {
        $year = (int) $time->format('Y');
        $yearText = match (true) {
            $year < 0 => sprintf('-%04d', -$year),
            $year > 9999 => '+' . $year,
            default => sprintf('%04d', $year),
        };
        $text = $yearText . $time->format('-m-d\TH:i');
        $micro = (int) $time->format('u');
        if ((int) $time->format('s') > 0 || $micro > 0) {
            $text .= $time->format(':s');
            if ($micro > 0) {
                $text .= $micro % 1000 === 0 ? sprintf('.%03d', intdiv($micro, 1000)) : sprintf('.%06d', $micro);
            }
        }

        return $text;
    }

    public function testHashMapOrderMatchesJava(): void
    {
        $lines = self::lines('HASHMAP_ORDER');
        self::assertGreaterThanOrEqual(10, count($lines));
        foreach ($lines as $line) {
            $entries = [];
            foreach (explode(',', $line[0]) as $i => $key) {
                $entries[] = [$key, $i];
            }
            $got = '';
            foreach (JavaMaps::hashMapOrder($entries) as [$key, $value]) {
                $got .= $key . '=' . $value . ',';
            }
            self::assertSame($line[1], $got, $line[0]);
        }
    }

    public function testLinkedMapOrderKeepsFirstPositionLastValue(): void
    {
        $ordered = JavaMaps::linkedMapOrder([['a', 1], ['b', 2], ['a', 3]]);
        self::assertSame([['a', 3], ['b', 2]], $ordered);
    }

    public function testHutoolJsonWritesLikeJava(): void
    {
        $lines = self::lines('HUTOOL_JSON');
        self::assertCount(11, $lines);
        foreach ($lines as $line) {
            try {
                $got = JVal::fromJava(self::jacksonValue($line[0]))->hutoolJson(true);
            } catch (JavaError $e) {
                $got = 'EXC ' . $e->javaClass . ': ' . $e->javaMessage;
            }
            self::assertSame($line[1], $got, $line[0]);
        }
    }

    /**
     * 七牛 parameters 的写出：键序取自 HashMap，值为 null 的键与数组里的 null 不写。
     */
    public function testQiniuParametersMatchJava(): void
    {
        $lines = self::lines('QINIU_BODY');
        self::assertCount(4, $lines);
        foreach ($lines as $line) {
            $params = [];
            if ($line[0] !== '<empty>') {
                $object = self::jacksonValue($line[0]);
                self::assertInstanceOf(\stdClass::class, $object);
                foreach (get_object_vars($object) as $key => $value) {
                    $params[] = [(string) $key, $value];
                }
            }
            self::assertSame(self::parameters($line[1]), self::parameters(QiniuSmsClient::sendBody('tpl', '', 1, $params)), $line[0]);
        }
    }

    private static function parameters(string $body): string
    {
        $start = (int) strpos($body, '"parameters":');
        $end = strrpos($body, ',"seq"');
        if ($end === false) {
            $end = strlen($body) - 1;
        }

        return substr($body, $start, $end - $start);
    }

    /**
     * Jackson 读到的 Object（同 NotifyJson 的值表示）。
     */
    private static function jacksonValue(string $text): mixed
    {
        $value = NotifyJson::decodeTemplateParams('{"v":' . $text . '}');
        self::assertNotNull($value);

        return $value->v;
    }

    public function testHutoolGettersMatchJava(): void
    {
        // Hutool 的字符串转数字另有千分位逗号、指数文本等写法，这里不支持（同 Go）
        $unsupported = ['"1,234"' => true, '"1e2"' => true];
        foreach (self::lines('GETSTR') as $line) {
            self::assertSame($line[1], self::nullable(self::probeValue($line[0])->str()), 'getStr ' . $line[0]);
        }
        foreach (self::lines('GETBOOL') as $line) {
            $b = self::probeValue($line[0])->boolean();
            self::assertSame($line[1], $b === null ? '<null>' : ($b ? 'true' : 'false'), 'getBool ' . $line[0]);
        }
        foreach (self::lines('GETINT') as $line) {
            if (isset($unsupported[$line[0]])) {
                continue;
            }
            $n = self::probeValue($line[0])->integer();
            self::assertSame($line[1], $n === null ? '<null>' : (string) $n, 'getInt ' . $line[0]);
        }
        foreach (self::lines('GETLONG') as $line) {
            if (isset($unsupported[$line[0]])) {
                continue;
            }
            $n = self::probeValue($line[0])->long();
            self::assertSame($line[1], $n === null ? '<null>' : (string) $n, 'getLong ' . $line[0]);
        }
    }

    public function testHutoolLocalDateTimeMatchesJava(): void
    {
        $shanghai = new \DateTimeZone('Asia/Shanghai');
        $now = new \DateTimeImmutable('2026-12-05 12:00:00', $shanghai);
        // RFC 2822 写法与公元前后的儒略历换算没有实现；HH:mm:ss 取当天，单独测（同 Go）
        $unsupported = ['"Fri Dec 05 04:05:06 CST 2026"' => true, '"0000-00-00 00:00:00"' => true, '"04:05:06"' => true];
        $lines = self::lines('GETLDT');
        self::assertGreaterThanOrEqual(40, count($lines));
        foreach ($lines as $line) {
            if (isset($unsupported[$line[0]])) {
                continue;
            }
            $result = self::probeValue($line[0])->localDateTime($shanghai, $now);
            self::assertSame($line[1], $result === null ? 'null' : self::localDateTimeString($result), 'getLocalDateTime ' . $line[0]);
        }
        $today = self::probeValue('"04:05:06"')->localDateTime($shanghai, $now);
        self::assertNotNull($today);
        self::assertSame('2026-12-05T04:05:06', self::localDateTimeString($today));
        $utc = self::probeValue('1764907506000')->localDateTime(new \DateTimeZone('UTC'), $now);
        self::assertNotNull($utc);
        self::assertSame('2025-12-05T04:05:06', self::localDateTimeString($utc));
    }

    public function testHutoolNumbersAndNestedValuesMatchJava(): void
    {
        $numbers = self::lines('NUM');
        self::assertCount(25, $numbers);
        $kinds = ['Integer' => JVal::INT, 'Long' => JVal::INT, 'String' => JVal::STRING, 'BigDecimal' => JVal::DECIMAL];
        foreach ($numbers as $line) {
            $value = self::probeValue($line[0]);
            self::assertSame($line[1], self::nullable($value->str()), 'getStr ' . $line[0]);
            self::assertSame($kinds[$line[2]], $value->kind, 'kind ' . $line[0]);
            self::assertSame($line[3], HutoolJson::parse('{"v":' . $line[0] . '}', false)->hutoolJson(false), 'toString ' . $line[0]);
        }
        $nested = self::lines('NESTED');
        self::assertCount(5, $nested);
        foreach ($nested as $line) {
            self::assertSame($line[1], self::nullable(HutoolJson::parse($line[0], false)->get('v')?->str()), $line[0]);
        }
        $dup = self::lines('DUP')[0];
        self::assertSame($dup[1], HutoolJson::parse('{"a":1,"b":2,"a":3}', false)->hutoolJson(false));
    }

    public function testHutoolParseObjectAndArrayMatchJava(): void
    {
        // Hutool 另外容忍单引号、无引号的键、尾逗号、XML 等，这里一律解析失败，不在比对范围内（同 Go）
        $lenient = ["{'a':'b'}" => true, '{a:1}' => true, '{"a":1,}' => true, '<a>1</a>' => true, '<html></html>' => true,
            '{"a":NaN}' => true, '{"a":01}' => true];
        foreach (self::lines('ODD_OBJ') as $line) {
            if (isset($lenient[$line[0]])) {
                continue;
            }
            try {
                $got = HutoolJson::parse($line[0], false)->hutoolJson(false);
            } catch (JavaError) {
                $got = null;
            }
            if (str_starts_with($line[1], 'EXC ')) {
                self::assertNull($got, 'parseObj 应失败 ' . $line[0]);
            } else {
                self::assertSame($line[1], $got, 'parseObj ' . $line[0]);
            }
        }
        foreach (self::lines('ODD_ARR') as $line) {
            try {
                $array = HutoolJson::parse($line[0], true);
            } catch (JavaError) {
                if (!str_starts_with($line[1], 'EXC ') && $line[0] !== '[{"a":1},]') {
                    self::fail('parseArray ' . $line[0]);
                }
                continue;
            }
            self::assertFalse(str_starts_with($line[1], 'EXC '), 'parseArray 应失败 ' . $line[0]);
            $classes = '';
            foreach ($array->items as $item) {
                $classes .= match ($item->kind) {
                    JVal::INT => 'Integer',
                    JVal::OBJECT => 'JSONObject',
                    JVal::ARRAY => 'JSONArray',
                    default => '',
                } . ',';
            }
            self::assertSame($line[1], $array->hutoolJson(true) . ' ' . $classes, 'parseArray ' . $line[0]);
        }
        $check = static function (string $input, string $want, \Closure $read): void {
            try {
                $result = $read(HutoolJson::parse($input, false));
                $got = $result === null ? 'null' : $result;
            } catch (JavaError $e) {
                $got = 'EXC ' . $e->javaClass;
            }
            $prefix = explode(':', $want, 2)[0];
            self::assertTrue($got === $prefix || $got === $want, $input . ' 得到 ' . $got . '，Java ' . $want);
        };
        foreach (self::lines('GETJSONARRAY') as $line) {
            $check($line[0], $line[1], static fn(JVal $o): ?string => $o->arrayOf('items')?->hutoolJson(true));
        }
        foreach (self::lines('GETJSONOBJECT') as $line) {
            $check($line[0], $line[1], static fn(JVal $o): ?string => $o->objectOf('v')?->hutoolJson(false));
        }
        foreach (self::lines('ARRAY0') as $line) {
            $check($line[0], $line[1], static function (JVal $o): ?string {
                $array = $o->arrayOf('v');
                if ($array === null) {
                    throw JavaError::nullPointer('array');
                }

                return $array->objectAt(0)?->hutoolJson(false);
            });
        }
    }

    public function testJavaIntegerParsingMatchesJava(): void
    {
        foreach (['INTEGER_VALUEOF' => 32, 'LONG_VALUEOF' => 64] as $tag => $bits) {
            $lines = self::lines($tag);
            self::assertCount(17, $lines);
            foreach ($lines as $line) {
                try {
                    $got = 'OK ' . JavaLang::parseInteger($line[0], $bits);
                } catch (JavaError $e) {
                    $got = 'EXC java.lang.' . $e->javaClass . ': ' . $e->javaMessage;
                }
                self::assertSame($line[1], $got, $tag . ' ' . $line[0]);
            }
        }
        foreach (['INTEGER_VALUEOF_NULL', 'LONG_VALUEOF_NULL'] as $tag) {
            try {
                JavaLang::parseInteger(null, 32);
                self::fail($tag);
            } catch (JavaError $e) {
                self::assertSame(self::lines($tag)[0][1], 'EXC java.lang.' . $e->javaClass . ': ' . $e->javaMessage);
            }
        }
    }

    public function testJavaSplitAndTrimMatchJava(): void
    {
        foreach (self::lines('SPLIT_TRIM') as $line) {
            self::assertSame($line[1], (string) JavaLang::splitSpaceLength(JavaLang::trim($line[0])), 'trim().split ' . $line[0]);
        }
        foreach (self::lines('SPLIT_RAW') as $line) {
            self::assertSame($line[1], (string) JavaLang::splitSpaceLength($line[0]), 'split ' . $line[0]);
        }
    }

    public function testSubBeforeAfterLastSpace(): void
    {
        $cases = [['id app', 'id', 'app'], [' id app', ' id', 'app'], ['id app ', 'id app', ''], ['id  app', 'id ', 'app'],
            ['id', 'id', ''], ['', '', ''], [' id', '', 'id']];
        foreach ($cases as [$in, $before, $after]) {
            self::assertSame($before, JavaLang::subBeforeLastSpace($in), $in);
            self::assertSame($after, JavaLang::subAfterLastSpace($in), $in);
        }
    }

    public function testDecodeParamMapMatchesJava(): void
    {
        // 键里带 `=` 的用例与按 `=` 拆分期望值冲突，单独断言（同 Go）
        foreach (self::lines('DECODE') as $line) {
            if ($line[0] === 'a%3D1=2' || $line[0] === 'a=1&amp;amp;b=2') {
                continue;
            }
            $want = [];
            foreach (explode(';', $line[1]) as $pair) {
                if ($pair === '') {
                    continue;
                }
                $kv = explode('=', $pair, 2);
                $want[$kv[0]] = ($kv[1] ?? '') === '<null>' ? null : ($kv[1] ?? '');
            }
            $got = JavaLang::decodeParamMap($line[0]);
            ksort($want);
            ksort($got);
            self::assertSame($want, $got, $line[0]);
        }
        self::assertSame(['a=1' => '2'], JavaLang::decodeParamMap('a%3D1=2'));
        $got = JavaLang::decodeParamMap('a=1&amp;amp;b=2');
        self::assertSame('1', $got['a'] ?? null);
        self::assertSame('2', $got['amp;b'] ?? null);

        $lines = self::lines('DECODEN');
        self::assertGreaterThanOrEqual(23, count($lines));
        foreach ($lines as $line) {
            $got = JavaLang::decodeParamMap($line[0]);
            self::assertSame($line[1], (string) count($got), $line[0]);
            for ($i = 2; $i + 1 < count($line); $i += 2) {
                self::assertArrayHasKey($line[$i], $got, $line[0]);
                self::assertSame($line[$i + 1] === '<null>' ? null : $line[$i + 1], $got[$line[$i]], $line[0] . ' 的 ' . $line[$i]);
            }
        }
    }

    public function testInstantParseMatchesJava(): void
    {
        $lines = self::lines('INSTANT');
        self::assertGreaterThanOrEqual(20, count($lines));
        foreach ($lines as $line) {
            $input = $line[0] === '<null>' ? null : $line[0];
            try {
                $got = 'OK ' . self::localDateTimeString(JavaLang::parseInstantUtc($input));
            } catch (JavaError $e) {
                if ($input === null) {
                    self::assertSame('NullPointerException: text', $e->javaClass . ': ' . $e->javaMessage);
                    continue;
                }
                $wantClass = str_replace('java.time.format.', '', explode(':', substr($line[1], 4), 2)[0]);
                self::assertStringStartsWith('EXC ', $line[1], 'Instant.parse ' . $line[0]);
                self::assertSame($wantClass, $e->javaClass, 'Instant.parse ' . $line[0]);
                continue;
            }
            self::assertNotNull($input);
            // PHP 的时间只到微秒：Java 九位的纳秒截成六位比对（写库按秒，MySQL 对小数秒四舍五入，截掉的三位不影响进位）
            self::assertSame((string) preg_replace('/\.(\d{6})\d{3}$/', '.$1', $line[1]), $got, 'Instant.parse ' . $line[0]);
        }
    }

    public function testHutoolQuoteEscapes(): void
    {
        $u = static fn(int $code): string => (string) mb_chr($code, 'UTF-8');
        $got = HutoolJson::quote('a/' . $u(0x7F) . $u(0x80) . $u(0xA0) . $u(0xA1) . $u(0x2010) . $u(0x2011) . $u(0x2027) . $u(0x2028)
            . $u(0x202F) . $u(0x2030) . $u(0x2066) . $u(0x206F) . $u(0x2070) . "\x01\"\\" . $u(0x1F600));
        $want = '"a/' . $u(0x7F) . '\\u0080\\u00a0' . $u(0xA1) . '\\u2010' . $u(0x2011) . $u(0x2027) . '\\u2028\\u202f' . $u(0x2030)
            . '\\u2066\\u206f' . $u(0x2070) . '\\u0001\\"\\\\' . $u(0x1F600) . '"';
        self::assertSame($want, $got);
        self::assertSame('""', HutoolJson::quote(''));
    }

    public function testBigDecimalText(): void
    {
        $cases = [['1.0', '1.0', '1'], ['1e2', '1E+2', '100'], ['-1.50e+3', '-1.50E+3', '-1500'], ['0.0000001', '1E-7', '0.0000001'],
            ['0.000001', '0.000001', '0.000001'], ['0e5', '0E+5', '0'], ['12345678.9', '12345678.9', '12345678.9'], ['-0.0', '0.0', '0']];
        foreach ($cases as [$in, $javaString, $plain]) {
            $d = BigDec::parse($in);
            self::assertNotNull($d, $in);
            self::assertSame($javaString, $d->javaString(), $in);
            self::assertSame($plain, $d->strippedPlain(), $in);
        }
    }
}
