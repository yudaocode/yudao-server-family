<?php

declare(strict_types=1);

namespace tests\Unit\framework\web\binding;

use app\framework\web\binding\MultipartDisposition;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * multipart 部件的 Content-Disposition，用例同 Go `web/disposition_test.go`、`spring_disposition_test.go`、
 * `spring_filename_test.go`：
 * - formDataPart 期望来自 Tomcat 10.1.55 FileUploadBase#getFieldName、#getFileName 在 JDK 17 上实跑；
 * - springDispositionValid 期望来自 Spring 6.2.19 ContentDisposition#parse 实跑（注释列是 Java 的结果）；
 * - springFilename 期望来自 JDK 17.0.17、Spring 6.2.19 实跑（tests/fixtures/framework/web/spring_filename_probe.jsonl，
 *   复制自 go/internal/framework/web/testdata，每行 [部件头, getFilename() 或 null, 异常类名或 null]）。
 * 只支持 UTF-8、ISO-8859-1、US-ASCII，GBK 编码字保留原值（已知差异）。
 */
final class MultipartDispositionTest extends TestCase
{
    private const string FILENAME_PROBE = __DIR__ . '/../../../../fixtures/framework/web/spring_filename_probe.jsonl';

    /**
     * @return list<array{string, ?string, string, bool}> [部件头, 字段名（null 表示不是表单部件）, 文件名, 是否文件]
     */
    public static function formDataParts(): array
    {
        return [
            ['form-data; name="token"', 'token', '', false],
            ['FORM-DATA; NAME="token"', 'token', '', false],
            ['form-dataX; name=a', 'a', '', false],
            ['attachment; name="a"', null, '', false],
            ['inline; name="a"', null, '', false],
            ['form-data', null, '', false],
            ['form-data; name=', null, '', false],
            ['form-data; name=""', null, '', false],
            ['form-data; name=" a "', 'a', '', false],
            ['form-data; name = a b ', 'a b', '', false],
            ['form-data; name="a;b"', 'a;b', '', false],
            ['form-data; name="a\"b"', 'a\"b', '', false],
            ['form-data; name=a; name=b', 'b', '', false],
            ['form-data; name=a; filename', 'a', '', true],
            ['form-data; name=a; filename=', 'a', '', true],
            ['form-data; name=a; filename=" x.txt "', 'a', 'x.txt', true],
            ["form-data; name*=UTF-8''%E4%B8%AD%E6%96%87", '中文', '', false],
            ['form-data; name="=?UTF-8?B?5Lit5paH?="', '中文', '', false],
            ['form-data; name="=?UTF-8?Q?a_b=3D?="', 'a b=', '', false],
            // Java 按 GBK 解码为「中文」；这里只支持 UTF-8、ISO-8859-1、US-ASCII，保留原值
            ['form-data; name="=?GBK?B?1tDOxA==?="', '=?GBK?B?1tDOxA==?=', '', false],
            ['form-data; name="=?UTF-8?X?abc?="', '=?UTF-8?X?abc?=', '', false],
            ['form-data; name="x =?UTF-8?B?5Lit?= =?UTF-8?B?5paH?= y"', 'x 中文 y', '', false],
            ['form-data; name=a;filename=b.txt', 'a', 'b.txt', true],
            ['form-data;name=a', 'a', '', false],
            ['form-data; Name=a; FileName=f', 'a', 'f', true],
            ["form-data; name=a\u{3000}", 'a', '', false],
            ["form-data; name=\u{a0}a", "\u{a0}a", '', false],
            ["form-data; name*=UTF-8''%ZZ", '', '', false],
            ["form-data; name*=x-unknown''abc", "x-unknown''abc", '', false],
            ["form-data; name*=ISO-8859-1''%E9", 'é', '', false],
            ['form-data; name="a"; filename="C:\\\\dir\\\\f.txt"', 'a', 'C:\\\\dir\\\\f.txt', true],
            ['form-data ; name=a', 'a', '', false],
            ['form-data; name=a b; filename="x;y"', 'a b', 'x;y', true],
            ['form-data; name="=?utf-8?Q?=E4=B8?="', "\u{fffd}", '', false],
            ['form-data; name="=?UTF-8?B?5Lit?=abc"', '中', '', false],
            ["form-data; name*=UTF-8''a%2", 'a', '', false],
            ['form-data; name="=?us-ascii?Q?=E9?="', 'é', '', false],
            // Java：Base64 非法时抛未捕获的 IllegalArgumentException；这里同 Go 按无法解码保留原值
            ['form-data; name="=?utf-8?B?!!?="', '=?utf-8?B?!!?=', '', false],
            ['form-data; name="a', '"a', '', false],
            ['form-data; name=a; filename="b', 'a', '"b', true],
            ['form-data; name="a"b"', 'a"b', '', false],
        ];
    }

    #[DataProvider('formDataParts')]
    public function testFormDataPart(string $disposition, ?string $name, string $filename, bool $isFile): void
    {
        $part = MultipartDisposition::formDataPart($disposition);
        if ($name === null) {
            self::assertNull($part);

            return;
        }
        self::assertSame(['name' => $name, 'filename' => $filename, 'isFile' => $isFile], $part);
    }

    /**
     * @return list<array{string, bool, string}> [部件头, 是否能解析, Java 的结果]
     */
    public static function springDispositions(): array
    {
        return [
            ['form-data; name="a"', true, 'OK'],
            ['form-data; name=a;', true, 'OK'],
            ['form-data; name="a";; ', true, 'OK'],
            ['form-data; name="a"; filename="x.txt"', true, 'OK'],
            ['form-data; name="a"; filename=""', true, 'OK'],
            ['form-data; name="a"; filename', false, 'ERR IllegalArgumentException'],
            ['form-data; name="a"; foo', false, 'ERR IllegalArgumentException'],
            ['form-data; name="a"; foo bar=1', true, 'OK'],
            ['form-data; name="a;b"; filename="x;y"', true, 'OK'],
            ['form-data; name="a\"; foo"', true, 'OK'],
            ['form-data; name="', false, 'ERR StringIndexOutOfBoundsException'],
            ['form-data; name="a"; size=12', true, 'OK'],
            ['form-data; name="a"; size=+12', true, 'OK'],
            ['form-data; name="a"; size=x', false, 'ERR NumberFormatException'],
            ['form-data; name="a"; size=', false, 'ERR NumberFormatException'],
            ['form-data; name="a"; size=99999999999999999999', false, 'ERR NumberFormatException'],
            ["form-data; name=\"a\"; filename*=UTF-8''%E4%B8%AD.txt", true, 'OK'],
            ["form-data; name=\"a\"; filename*=utf8''a.txt", true, 'OK'],
            ["form-data; name=\"a\"; filename*=ISO-8859-1'en'a%E9.txt", true, 'OK'],
            ["form-data; name=\"a\"; filename*=latin1''a.txt", true, 'OK'],
            ["form-data; name=\"a\"; filename*=GBK''a.txt", false, 'ERR IllegalArgumentException'],
            ["form-data; name=\"a\"; filename*=US-ASCII''a.txt", false, 'ERR IllegalArgumentException'],
            ["form-data; name=\"a\"; filename*=x-unknown''a.txt", false, 'ERR UnsupportedCharsetException'],
            ["form-data; name=\"a\"; filename*=''a.txt", false, 'ERR IllegalCharsetNameException'],
            ["form-data; name=\"a\"; filename*=UTF-8''a%zz", false, 'ERR IllegalArgumentException'],
            ["form-data; name=\"a\"; filename*=UTF-8''a%+1", true, 'OK'],
            ["form-data; name=\"a\"; filename*=UTF-8''a%-1", true, 'OK'],
            ["form-data; name=\"a\"; filename*=UTF-8''a%2", false, 'ERR IllegalArgumentException'],
            ["form-data; name=\"a\"; filename*=UTF-8''a%", false, 'ERR IllegalArgumentException'],
            ["form-data; name=\"a\"; filename*=UTF-8''a b", false, 'ERR IllegalArgumentException'],
            ["form-data; name=\"a\"; filename*=UTF-8''中", false, 'ERR IllegalArgumentException'],
            ['form-data; name="a"; filename*=plain.txt', true, 'OK'],
            ["form-data; name=\"a\"; filename*=\"UTF-8''a.txt\"", true, 'OK'],
            ["form-data; name=\"a\"; filename*=UTF-8'a.txt", false, 'ERR IllegalArgumentException'],
            ["form-data; name=\"a\"; filename=\"x\"; filename*=GBK''a", false, 'ERR IllegalArgumentException'],
            ["form-data; name=\"a\"; filename*=UTF-8''ok.txt; filename=\"=?UTF-8?B?5?=\"", true, 'OK'],
            ['form-data; name="a"; filename="=?UTF-8?B?5Lit?="', true, 'OK'],
            ['form-data; name="a"; filename="=?UTF-8?B?5L?="', true, 'OK'],
            ['form-data; name="a"; filename="=?UTF-8?B?5?="', false, 'ERR IllegalArgumentException'],
            ['form-data; name="a"; filename="=?UTF-8?B?5Lit==?="', false, 'ERR IllegalArgumentException'],
            ['form-data; name="a"; filename="=?UTF-8?B?5Li==?="', false, 'ERR IllegalArgumentException'],
            ['form-data; name="a"; filename="=?UTF-8?B?5Li=?="', true, 'OK'],
            ['form-data; name="a"; filename="=?UTF-8?B?5L==?="', true, 'OK'],
            ['form-data; name="a"; filename="=?UTF-8?B?5L=?="', false, 'ERR IllegalArgumentException'],
            ['form-data; name="a"; filename="=?GBK?B?1tA=?="', true, 'OK'],
            // 与 Java 不同（同 Go）：JDK 不支持的字符集名 Java 报错，这里无法逐个判定，按支持处理
            ['form-data; name="a"; filename="=?x-unknown?B?YQ==?="', true, 'ERR UnsupportedCharsetException'],
            ['form-data; name="a"; filename="=?-x?B?YQ==?="', false, 'ERR IllegalCharsetNameException'],
            ['form-data; name="a"; filename="=?UTF-8?Q?a=E4=B8=AD?="', true, 'OK'],
            ['form-data; name="a"; filename="=?UTF-8?Q?a=ZZ?="', false, 'ERR IllegalArgumentException'],
            ['form-data; name="a"; filename="=?UTF-8?Q?a=E?="', true, 'OK'],
            ['form-data; name="a"; filename="=?UTF-8?Q?a_b?="', true, 'OK'],
            ['form-data; name="a"; filename="=?bogus"', true, 'OK'],
            ['form-data; name="a"; filename="=?UTF-8?B?5Lit?= =?UTF-8?B?5?="', false, 'ERR IllegalArgumentException'],
            ['form-dataX; name=a', true, 'OK'],
            ['form-data;name=a;filename=b', true, 'OK'],
            ['form-data; name=a; creation-date="bad"', true, 'OK'],
            ['form-data; name=a; NAME=b; FileName=c', true, 'OK'],
            ['form-data; name=a; filename= x ', true, 'OK'],
            ["form-data; name=\"a\"; filename*=iso-ir-100''a.txt", true, 'OK'],
            ["form-data; name=\"a\"; filename*=819''a.txt", true, 'OK'],
            ["form-data; name=\"a\"; filename*=IBM-819''a.txt", true, 'OK'],
            ["form-data; name=\"a\"; filename*=ISO_8859-1:1987''a.txt", true, 'OK'],
            ["form-data; name=\"a\"; filename*=Iso-Ir-100''a.txt", true, 'OK'],
            ["form-data; name=\"a\"; filename*=iso-latin-1''a.txt", false, 'ERR UnsupportedCharsetException'],
            ["form-data; name=\"a\"; filename*=latin-1''a.txt", false, 'ERR UnsupportedCharsetException'],
            ["form-data; name=\"a\"; filename*=UNICODE-1-1-UTF-8''a.txt", true, 'OK'],
            ["form-data; name=\"a\"; filename*=UTF_8''a.txt", false, 'ERR UnsupportedCharsetException'],
            ["form-data; name=\"a\"; filename*=ascii7''a.txt", false, 'ERR IllegalArgumentException'],
            ["form-data; name=\"a\"; filename*=ANSI_X3.4-1968''a.txt", false, 'ERR IllegalArgumentException'],
        ];
    }

    #[DataProvider('springDispositions')]
    public function testSpringDispositionValid(string $header, bool $valid, string $java): void
    {
        self::assertSame($valid, MultipartDisposition::springDispositionValid($header), 'Java ' . $java);
    }

    public function testSpringFilenameMatchesJava(): void
    {
        $lines = file(self::FILENAME_PROBE, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        self::assertCount(54, $lines);
        foreach ($lines as $line) {
            $item = json_decode($line, true, 4, JSON_THROW_ON_ERROR);
            self::assertIsArray($item);
            [$header, $want, $exception] = $item;
            self::assertIsString($header);
            if ($exception !== null) {
                self::assertFalse(MultipartDisposition::springDispositionValid($header), $header . '：Java 抛 ' . $exception);
                continue;
            }
            self::assertTrue(MultipartDisposition::springDispositionValid($header), $header . '：Java 能解析');
            $got = MultipartDisposition::springFilename($header);
            if (str_contains($header, '?GBK?')) {
                $raw = explode('filename="', $header, 2)[1];
                self::assertSame(str_ends_with($raw, '"') ? substr($raw, 0, -1) : $raw, $got, $header . '：GBK 编码字保留原值');
                continue;
            }
            self::assertSame($want, $got, $header);
        }
    }
}
