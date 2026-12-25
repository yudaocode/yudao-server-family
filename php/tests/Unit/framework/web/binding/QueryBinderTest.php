<?php

declare(strict_types=1);

namespace tests\Unit\framework\web\binding;

use app\framework\common\exception\ServiceException;
use app\framework\web\binding\MultipartForm;
use app\framework\web\binding\Params;
use app\framework\web\binding\QueryBinder;
use app\framework\web\LocalDate;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * 查询对象（`@ModelAttribute`）绑定与 Spring 6.2.19 实跑逐条对照：
 * - `fixtures/framework/web/time_range/`：复制自 nodejs/src/framework/web/binding/testdata 的三份探针（BinderProbe、
 *   BinderProbeExtra、BinderProbeR9 用 ServletRequestDataBinder 与 DefaultFormattingConversionService 实跑，字段只带
 *   `@DateTimeFormat`）。spring_probe / spring_probe_extra 每行「查询串、结果、[pageNo]」，结果为 `OK [数组]`、
 *   `ERR count=… field=… msg=第一个字段错误`、`EXC 异常类: 消息`；r9 每行「查询串、OK 或 ERR fields=… first=…、createTime=…、
 *   pageNo=…、readStatus=…」。查询串按 `&`、第一个 `=` 拆分，不做 URL 解码。
 * - `fixtures/framework/web/date_query/`：固定 Java 9be291b8 生成的 PageReqVO 经 Spring MVC 实跑（LocalDate 与 LocalDate[]）。
 */
final class QueryBinderTest extends TestCase
{
    private const string FIXTURES = __DIR__ . '/../../../../fixtures/framework/web/';

    /** 有意不同：年份只认 0000～9999 的四位数（php/AGENTS.md 第 13 节），Spring 的 ISO 回退接受带符号的扩展年份与负数年份。 */
    private const array KNOWN_DIFFERENCES = [
        'createTime=+12024-01-01T00:00:00',
        'createTime=-0001-01-01T00:00:00',
        'createTime=-0001-01-01 00:00:00',
    ];

    private static function zone(): \DateTimeZone
    {
        return new \DateTimeZone('Asia/Shanghai');
    }

    /**
     * 不做 URL 解码的参数表（探针的查询串原样）。
     */
    private static function rawParams(string $query): Params
    {
        $values = [];
        foreach (explode('&', $query) as $pair) {
            $at = strpos($pair, '=');
            $values[$at === false ? $pair : substr($pair, 0, $at)][] = $at === false ? '' : substr($pair, $at + 1);
        }

        return new Params($values);
    }

    /** LocalDateTime#toString：秒与小数为零时省略秒。 */
    private static function javaToString(?\DateTimeImmutable $time): string
    {
        if ($time === null) {
            return 'null';
        }
        $micros = (int) $time->format('u');
        $text = $time->format('Y-m-d\TH:i');
        if ($time->format('s') !== '00' || $micros !== 0) {
            $text .= ':' . $time->format('s');
        }
        if ($micros !== 0) {
            $text .= $micros % 1000 === 0 ? sprintf('.%03d', intdiv($micros, 1000)) : sprintf('.%06d', $micros);
        }

        return $text;
    }

    /**
     * @param list<?\DateTimeImmutable> $values
     */
    private static function arrayText(array $values): string
    {
        return '[' . implode(', ', array_map(self::javaToString(...), $values)) . ']';
    }

    /**
     * @return list<list<string>>
     */
    private static function rows(string $file): array
    {
        $lines = file(self::FIXTURES . $file, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);

        return array_map(static fn(string $line): array => explode("\t", $line), $lines);
    }

    /** @return iterable<string, array{string, string, string, string}> */
    public static function invalidNumbers(): iterable
    {
        yield '重复页码' => ['pageNo= ABC &pageNo=12', 'pageNo', 'Integer', 'For input string: "ABC,12"'];
        yield '首项纯空白' => ['pageNo= &pageNo=12', 'pageNo', 'Integer', 'For input string: ",12"'];
        yield '重复用户编号' => ['userId=0xG&userId=12', 'userId', 'Long', 'For input string: "G,12" under radix 16'];
    }

    /** Spring 6.2.19 ServletRequestDataBinder 绑定 Java 9be291b 的 NotifyMessagePageReqVO。 */
    #[DataProvider('invalidNumbers')]
    public function testRepeatedNumberMismatch(string $query, string $name, string $type, string $reason): void
    {
        $binder = new QueryBinder(self::rawParams($query), self::zone());
        $binder->page(true);
        $binder->long('userId');
        try {
            $binder->check();
            self::fail('应当报告数值转换失败');
        } catch (ServiceException $error) {
            self::assertSame(400, $error->errorCode);
            self::assertSame("请求参数不正确:Failed to convert property value of type 'java.lang.String[]' to required type 'java.lang."
                . $type . "' for property '" . $name . "'; " . $reason, $error->errorMsg);
        }
    }

    public function testRepeatedNumberUsesFirstValue(): void
    {
        $binder = new QueryBinder(self::rawParams('pageNo=1&pageNo=bad&userId=&userId=12'), self::zone());
        self::assertSame(1, $binder->page(true)->pageNo);
        self::assertNull($binder->long('userId'));
        $binder->check();
    }

    public function testSpringProbeRowCounts(): void
    {
        self::assertCount(60, self::rows('time_range/spring_probe.tsv'));
        self::assertCount(33, self::rows('time_range/spring_probe_extra.tsv'));
        self::assertCount(32, self::rows('time_range/spring_probe_r9.tsv'));
    }

    /**
     * @return iterable<string, array{string, string, ?string}>
     */
    public static function springProbe(): iterable
    {
        foreach (['time_range/spring_probe.tsv', 'time_range/spring_probe_extra.tsv'] as $file) {
            foreach (self::rows($file) as $number => $row) {
                yield $file . ':' . ($number + 1) => [$row[0], $row[1], $row[2] ?? null];
            }
        }
    }

    #[DataProvider('springProbe')]
    public function testTimeValuesMatchSpring(string $query, string $probed, ?string $pageNo): void
    {
        $binder = new QueryBinder(self::rawParams($query), self::zone());
        $boundPageNo = $binder->int('pageNo');
        if (in_array($query, self::KNOWN_DIFFERENCES, true)) {
            $binder->timeValues('createTime', [QueryBinder::DATE_TIME_FORMAT]);
            $this->expectException(ServiceException::class);
            $binder->check();

            return;
        }
        if ($pageNo !== null && !str_starts_with($probed, 'EXC ')) {
            self::assertSame($pageNo, 'pageNo=' . ($boundPageNo === null ? 'null' : (string) $boundPageNo));
        }
        if (str_starts_with($probed, 'EXC ')) {
            $exception = self::capture('/^EXC (?:[\w.]+\.)?(\w+): /', $probed);
            try {
                $binder->timeValues('createTime', [QueryBinder::DATE_TIME_FORMAT]);
                self::fail('应当抛出系统异常 ' . $exception);
            } catch (ServiceException $e) {
                self::fail('应当是系统异常，实际为绑定错误：' . $e->errorMsg);
            } catch (\RuntimeException $e) {
                self::assertStringStartsWith($exception . ': ', $e->getMessage());
            }

            return;
        }
        $values = $binder->timeValues('createTime', [QueryBinder::DATE_TIME_FORMAT]);
        if (str_starts_with($probed, 'OK ')) {
            $binder->check();
            // Spring 未赋值时数组为 null（`OK null`）；这里不区分未赋值与空数组，两者都不加时间条件
            self::assertSame($probed === 'OK null' ? 'OK []' : $probed, 'OK ' . self::arrayText($values));

            return;
        }
        $expected = self::capture('/^ERR count=\d+ field=\S+ msg=(.*)$/', $probed);
        try {
            $binder->check();
            self::fail('应当抛出绑定错误');
        } catch (ServiceException $e) {
            self::assertSame([400, '请求参数不正确:' . $expected], [$e->errorCode, $e->errorMsg]);
        }
    }

    /**
     * @return iterable<string, list<string>>
     */
    public static function r9Probe(): iterable
    {
        foreach (self::rows('time_range/spring_probe_r9.tsv') as $number => $row) {
            yield 'r9:' . ($number + 1) => $row;
        }
    }

    /**
     * `!name`、`_name`、`name[]` 的组合与错误先后、Boolean 的转换文案。
     */
    #[DataProvider('r9Probe')]
    public function testMarkersDefaultsAndBooleanMatchSpring(string $query, string $outcome, string $createTime, string $pageNo, string $readStatus): void
    {
        $binder = new QueryBinder(self::rawParams($query), self::zone());
        $times = $binder->timeValues('createTime', [QueryBinder::DATE_TIME_FORMAT]);
        $boundPageNo = $binder->int('pageNo');
        $boundReadStatus = $binder->bool('readStatus');
        $thrown = null;
        try {
            $binder->check();
        } catch (ServiceException $e) {
            $thrown = $e;
        }
        if (in_array($query, self::KNOWN_DIFFERENCES, true)) {
            self::assertSame('OK', $outcome);
            self::assertNotNull($thrown);

            return;
        }
        self::assertSame($pageNo, 'pageNo=' . ($boundPageNo === null ? 'null' : (string) $boundPageNo));
        self::assertSame($readStatus, 'readStatus=' . ($boundReadStatus === null ? 'null' : ($boundReadStatus ? 'true' : 'false')));
        if ($outcome === 'OK') {
            self::assertNull($thrown, $thrown === null ? '' : $thrown->errorMsg);
            self::assertSame($createTime === 'createTime=null' ? 'createTime=[]' : $createTime, 'createTime=' . self::arrayText($times));

            return;
        }
        $expected = self::capture('/^ERR fields=\S+ first=(.*)$/', $outcome);
        self::assertNotNull($thrown);
        self::assertSame('请求参数不正确:' . $expected, $thrown->errorMsg);
    }

    /**
     * 探针记录里第一个捕获组；记录格式不对时测试失败。
     */
    private static function capture(string $pattern, string $text): string
    {
        if (preg_match($pattern, $text, $m) !== 1 || !isset($m[1])) {
            self::fail('探针记录格式不对：' . $text);
        }

        return $m[1];
    }

    /**
     * MultipartFile 字段：有文件部件时取文件，不看同名参数；只有参数时报类型错误，多个值的来源类型是 String[]；`_name` 取空值。
     * 单个文本与「文件优先」同 e2e/tests/test_infra_file.py `test_file_sent_as_text`（固定 Java 实跑）。
     */
    public function testFileField(): void
    {
        $form = MultipartForm::of([], [['field' => 'file', 'filename' => 'a.txt', 'content' => 'abc'], ['field' => 'file', 'filename' => 'b.txt', 'content' => 'b']]);
        $binder = new QueryBinder(self::rawParams('file=x'), self::zone());
        self::assertSame('a.txt', $binder->file('file', $form)?->filename);
        $binder->check();

        foreach (['other=x', '_file=x'] as $query) {
            $binder = new QueryBinder(self::rawParams($query), self::zone());
            self::assertNull($binder->file('file', null), $query);
            $binder->check();
        }

        $target = 'org.springframework.web.multipart.MultipartFile';
        foreach (['file=x' => 'java.lang.String', 'file=' => 'java.lang.String', 'file[]=x' => 'java.lang.String', 'file=x&file=y' => 'java.lang.String[]'] as $query => $source) {
            $binder = new QueryBinder(self::rawParams($query), self::zone());
            self::assertNull($binder->file('file', MultipartForm::of([], [])), $query);
            try {
                $binder->check();
                self::fail('应当报告类型错误：' . $query);
            } catch (ServiceException $e) {
                self::assertSame([400, "请求参数不正确:Failed to convert property value of type '{$source}' to required type '{$target}' for property 'file'; "
                    . "Cannot convert value of type '{$source}' to required type '{$target}' for property 'file': no matching editors or conversion strategy found"], [$e->errorCode, $e->errorMsg], $query);
            }
        }
    }

    /** Java 9be291b JobLogPageReqVO，Spring 6.2.19 ServletRequestDataBinder 实跑。 */
    public function testJobLogScalarTimeMatchesSpring(): void
    {
        $time = '2025-02-03 10:00:00';
        $bind = static function (string $query): ?\DateTimeImmutable {
            $binder = new QueryBinder(self::rawParams($query), self::zone());
            $value = $binder->time('beginTime', QueryBinder::FORMAT_FIRST);
            $binder->check();

            return $value;
        };
        self::assertSame('2025-02-03T10:00', self::javaToString($bind("beginTime[]={$time}")));
        self::assertSame('2025-02-03T10:00', self::javaToString($bind("beginTime={$time}&beginTime=bad")));
        try {
            $bind("beginTime=bad&beginTime={$time}");
            self::fail('重复参数首个无效应当报错');
        } catch (ServiceException $e) {
            self::assertStringContainsString("type 'java.lang.String[]' to required type 'java.time.LocalDateTime'", $e->errorMsg);
            self::assertStringContainsString('@org.springframework.format.annotation.DateTimeFormat @io.swagger.v3.oas.annotations.media.Schema', $e->errorMsg);
        }
        foreach (["beginTime[0]={$time}", "beginTime={$time}&beginTime[0]=bad"] as $query) {
            try {
                $bind($query);
                self::fail('标量时间不应忽略下标');
            } catch (\RuntimeException $e) {
                self::assertStringContainsString("Invalid property 'beginTime'", $e->getMessage());
            }
        }
    }

    /**
     * 手写分页 VO 的注解顺序：先 @DateTimeFormat 后 @Schema 的字段（TenantPageReqVO.createTime 等）与默认的先 @Schema；
     * 多个同名值报第一个不是 ISO 写法的值（e2e/support/fixtures/hand_datetime_java_probe.tsv 的对应行）。
     */
    public function testAnnotationOrderAndRepeatedValuesMatchHandProbe(): void
    {
        $message = static function (string $query, bool $formatFirst): string {
            $binder = new QueryBinder(Params::parse($query), self::zone());
            $binder->timeRange('createTime', $formatFirst ? QueryBinder::FORMAT_FIRST : QueryBinder::SCHEMA_FIRST);
            try {
                $binder->check();
            } catch (ServiceException $e) {
                return $e->errorMsg;
            }

            return 'OK';
        };
        $prefix = "请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime' "
            . "for property 'createTime[0]'; Failed to convert from type [java.lang.String] to type [";
        self::assertSame($prefix . '@io.swagger.v3.oas.annotations.media.Schema @org.springframework.format.annotation.DateTimeFormat '
            . 'java.time.LocalDateTime] for value [bad]', $message('createTime%5B0%5D=bad', false));
        self::assertSame($prefix . '@org.springframework.format.annotation.DateTimeFormat @io.swagger.v3.oas.annotations.media.Schema '
            . 'java.time.LocalDateTime] for value [bad]', $message('createTime%5B0%5D=bad', true));
        $repeated = "请求参数不正确:Failed to convert property value of type 'java.lang.String[]' to required type 'java.time.LocalDateTime[]' "
            . "for property 'createTime'; Failed to convert from type [java.lang.String] to type [java.time.LocalDateTime] for value [";
        self::assertSame($repeated . '2025-02-03 10:00:00]', $message('createTime=2025-02-03%2010:00:00&createTime=%202025-02-04%2010:00:00', false));
        self::assertSame($repeated . 'bad]', $message('createTime=2025-02-03T10:00:00&createTime=bad', false));
        self::assertSame('OK', $message('createTime=2025-02-03%2010:00:00&createTime=2025-02-04T10:00:00', false));
        self::assertSame('OK', $message('createTime=2025-02-03T10:00:00.,2025-02-03T10:00:00.', false));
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
        $binder = new QueryBinder(Params::parse(str_replace(' ', '%20', $query)), self::zone());
        [$start, $end] = $binder->timeRange('t');
        $binder->check();

        self::assertSame($from, $start?->format('Y-m-d H:i:s'));
        self::assertSame($to, $end?->format('Y-m-d H:i:s'));
    }

    /**
     * @return iterable<string, array{string, string}>
     */
    public static function badTimeRanges(): iterable
    {
        yield '逗号分隔，第三项无效' => ['t=2026-01-01 00:00:00,2026-01-02 00:00:00,bad', "for property 't'"];
        yield '下标，第三项无效' => ['t[0]=2026-01-01 00:00:00&t[1]=2026-01-02 00:00:00&t[2]=bad', "for property 't[2]'"];
        yield '下标，第十一项无效' => ['t[0]=2026-01-01 00:00:00&t[10]=bad', "for property 't[10]'"];
    }

    #[DataProvider('badTimeRanges')]
    public function testTimeRangeRejectsInvalidLaterElement(string $query, string $property): void
    {
        $binder = new QueryBinder(Params::parse(str_replace(' ', '%20', $query)), self::zone());
        $binder->timeRange('t');
        try {
            $binder->check();
            self::fail('应当抛出绑定错误');
        } catch (ServiceException $e) {
            self::assertSame(400, $e->errorCode);
            self::assertStringContainsString($property, $e->errorMsg);
            self::assertStringEndsWith('bad]', $e->errorMsg);
        }
    }

    /**
     * @template T
     * @param \Closure(QueryBinder): T $bind
     * @return T
     */
    private static function bindChecked(string $query, \Closure $bind): mixed
    {
        $binder = new QueryBinder(Params::parse($query), self::zone());
        $value = $bind($binder);
        $binder->check();

        return $value;
    }

    /**
     * 代码生成 DATE 列的查询（16bb5e2，固定 Java MVC 实测）：单个 LocalDate 只接受 yyyy-MM-dd；LocalDate[] 带
     * yyyy-MM-dd HH:mm:ss 格式，纯日期与空格分隔的日期时间可以，T 分隔不行。
     */
    public function testDateMatchesSpringLocalDateBinding(): void
    {
        $date = static fn(QueryBinder $binder): ?LocalDate => $binder->date('d');
        self::assertSame('2000-01-02', self::bindChecked('d=2000-01-02', $date)?->toString());
        self::assertNull(self::bindChecked('d=%20', $date));
        self::assertNull(self::bindChecked('', $date));
        foreach (['2000-01-02 12:00:00', '2000-01-02T12:00:00', '2000-02-30', ' 2000-01-02'] as $text) {
            try {
                self::bindChecked('d=' . rawurlencode($text), $date);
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
        $range = static fn(QueryBinder $binder): array => $binder->dateRange('d');
        foreach (['2000-01-02', '2000-01-02 12:00:00', '2000-01-02 23:59:59'] as $text) {
            [$from, $to] = self::bindChecked('d=' . rawurlencode($text) . '&d=' . rawurlencode($text), $range);
            self::assertSame('2000-01-02', $from?->toString(), $text);
            self::assertSame('2000-01-02', $to?->toString(), $text);
        }
        [$from, $to] = self::bindChecked('d[1]=2000-01-03&d[0]=2000-01-01%2000:00:00', $range);
        self::assertSame(['2000-01-01', '2000-01-03'], [$from?->toString(), $to?->toString()]);
        self::assertSame([null, null], self::bindChecked('d=,', $range));
        foreach (['2000-01-02T12:00:00', '2000-02-30', '2000-01-02 24:00:00'] as $text) {
            try {
                self::bindChecked('d=2000-01-01&d=' . rawurlencode($text), $range);
                self::fail('应当抛出绑定错误：' . $text);
            } catch (ServiceException $e) {
                // 第一个值是 ISO 日期，回退转换报第二个
                self::assertSame(400, $e->errorCode);
                self::assertSame("请求参数不正确:Failed to convert property value of type 'java.lang.String[]' to required type "
                    . "'java.time.LocalDate[]' for property 'd'; Failed to convert from type [java.lang.String] to type "
                    . '[java.time.LocalDate] for value [' . $text . ']', $e->errorMsg);
            }
        }
    }

    /**
     * 固定 Java 9be291b8 生成的 PageReqVO（EQ 为 `@Schema LocalDate`，BETWEEN 为 `@Schema @DateTimeFormat LocalDate[]`）经 Spring
     * MVC 6.2.19 实跑的 41 组查询（`date_query/java_9be291b8.tsv`：条件、查询串、Java 的响应），逐条比较业务码、文案与绑定结果
     * （BETWEEN 只比前两项，Mapper 只用前两项）。
     */
    public function testDateQueryMatchesFixedJava(): void
    {
        self::replayDateQueryFixture('java_9be291b8.tsv', 41);
    }

    /**
     * BETWEEN 普通写法、`name[]` 与下标写法混用：Java 不看参数出现的先后（普通写法先设置、下标按参数名排序随后、回退的
     * `name[]` 最后整体替换），非法下标按系统异常。同一份生成 PageReqVO 的 Spring MVC 实跑 30 组（`java_9be291b8_mixed.tsv`）。
     */
    public function testDateRangeMixedOrderMatchesFixedJava(): void
    {
        self::replayDateQueryFixture('java_9be291b8_mixed.tsv', 30);
    }

    private static function replayDateQueryFixture(string $file, int $count): void
    {
        $lines = file(self::FIXTURES . 'date_query/' . $file, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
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
            try {
                $actual = ['code' => 0, 'parsed' => $kind === 'eq'
                    ? (self::bindChecked($query, static fn(QueryBinder $binder): ?LocalDate => $binder->date('birthDate'))?->toString() ?? 'null')
                    : array_map(static fn(?LocalDate $date): ?string => $date?->toString(), self::bindChecked($query, static fn(QueryBinder $binder): array => $binder->dateRange('birthDate')))];
            } catch (ServiceException $e) {
                $actual = ['code' => $e->errorCode, 'msg' => $e->errorMsg];
            } catch (\RuntimeException) {
                $actual = ['code' => 500, 'msg' => '系统异常'];
            }
            self::assertSame($expected, $actual, $kind . ' ' . $query);
        }
    }
}
