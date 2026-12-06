<?php

declare(strict_types=1);

namespace tests\Unit\infra\file\filetype;

use app\infra\file\filetype\FileTypes;
use PHPUnit\Framework\TestCase;

/**
 * 对照 Java（Apache Tika 3.3.1 经 FileTypeUtils）实跑结果的用例表，逐条比对 FileTypes。
 */
final class FileTypesTest extends TestCase
{
    /** 最多展示的不一致条数。 */
    private const int MAX_REPORT = 40;

    public function testDetectMatchesTika(): void
    {
        $corpus = Fixtures::corpus();
        $rows = Fixtures::tsv('detect_cases.tsv');
        $failures = [];
        foreach ($rows as [$id, $rawName, $want]) {
            self::assertArrayHasKey($id, $corpus, '语料缺少 ' . $id);
            $got = FileTypes::detect($corpus[$id], Fixtures::unescape($rawName));
            if ($got !== $want) {
                $failures[] = sprintf('detect(%s, %s) = %s，Java 为 %s', $id, $rawName, $got, $want);
            }
        }
        self::assertSame([], array_slice($failures, 0, self::MAX_REPORT), sprintf('共 %d 条用例，不一致 %d', count($rows), count($failures)));
        self::assertGreaterThan(1000, count($rows));
    }

    /**
     * 为 Tika 的每一条 magic 合成命中样本及其变体（截断、前缀、后接 HTML），逐条比对识别结果，
     * 覆盖全部 magic 的写法以及优先级、长度排序。
     */
    public function testMagicSamplesMatchTika(): void
    {
        $gz = Fixtures::read('magic_samples.tsv.gz');
        $raw = gzdecode($gz);
        self::assertIsString($raw);
        $rows = Fixtures::tsvRows($raw);
        $failures = [];
        foreach ($rows as $row) {
            $data = hex2bin($row[0]);
            self::assertIsString($data);
            $got = FileTypes::detect($data, null);
            if ($got !== $row[2]) {
                $failures[] = sprintf('detect(%s) = %s，Java 为 %s', $row[0], $got, $row[2]);
            }
        }
        self::assertSame([], array_slice($failures, 0, 30), sprintf('共 %d 条样本，不一致 %d', count($rows), count($failures)));
        self::assertGreaterThan(1000, count($rows));
    }

    public function testDetectByNameMatchesTika(): void
    {
        $rows = Fixtures::tsv('name_cases.tsv');
        $failures = [];
        foreach ($rows as $row) {
            $name = Fixtures::unescape($row[0]);
            self::assertNotNull($name);
            $got = FileTypes::detectByName($name);
            if ($got !== $row[1]) {
                $failures[] = sprintf('detectByName(%s) = %s，Java 为 %s', $row[0], $got, $row[1]);
            }
        }
        self::assertSame([], array_slice($failures, 0, self::MAX_REPORT), sprintf('共 %d 条用例，不一致 %d', count($rows), count($failures)));
    }

    /**
     * 对应 FileTypeUtils#getExtension、isImage、isScriptable。
     */
    public function testExtensionMatchesTika(): void
    {
        $rows = Fixtures::tsv('ext_cases.tsv');
        $failures = [];
        foreach ($rows as $row) {
            $mime = Fixtures::unescape($row[0]);
            if ($mime === null) {
                // 只有 isImage / isScriptable 对 null 的返回值可比，extension 的参数不是可空字符串
                self::assertSame('false', $row[2]);
                self::assertSame('false', $row[3]);
                self::assertFalse(FileTypes::isImage(null));
                self::assertFalse(FileTypes::isScriptable(null));

                continue;
            }
            $wantExt = Fixtures::unescape($row[1]) ?? '';
            $got = FileTypes::extension($mime);
            $image = FileTypes::isImage($mime);
            $scriptable = FileTypes::isScriptable($mime);
            if ($got !== $wantExt || ($row[2] === 'true') !== $image || ($row[3] === 'true') !== $scriptable) {
                $failures[] = sprintf(
                    '%s: extension=%s isImage=%s isScriptable=%s，Java 为 %s %s %s',
                    $row[0],
                    $got,
                    var_export($image, true),
                    var_export($scriptable, true),
                    $wantExt,
                    $row[2],
                    $row[3],
                );
            }
        }
        self::assertSame([], array_slice($failures, 0, self::MAX_REPORT), sprintf('共 %d 条用例，不一致 %d', count($rows), count($failures)));
    }

    /**
     * 固定几条调用方关心的 Tika 行为（它们同样出现在 detect_cases.tsv 里，这里写明意图）。
     */
    public function testKnownTikaBehaviors(): void
    {
        $svg = '<svg xmlns="http://www.w3.org/2000/svg"/>';
        $cases = [
            '空内容按文件名' => ['', 'a.png', 'image/png'],
            '空内容没有文件名' => ['', null, FileTypes::OCTET_STREAM],
            '内容是 SVG 文件名是 png，仍是 svg 的 magic' => [$svg, 'a.png', 'image/svg+xml'],
            '开头有空白的 SVG 不被识别为 svg' => ["\n  " . $svg, null, 'text/plain'],
            '路径取最后一段' => ['', 'dir/sub/a.png', 'image/png'],
            '文件名线索只能细分已识别的类型：text/plain 不会变成 image/png' => ['hello', 'a.png', 'text/plain'],
            'text/plain 可以细分为 text/csv' => ['hello', 'a.csv', 'text/csv'],
            '# 之前才是 path，扩展名在 fragment 里就丢失' => ['', 'a#b.png', FileTypes::OCTET_STREAM],
            'fragment 之前的 path 才是文件名' => ['', 'a.png#x.txt', 'image/png'],
            '? 之后的 query 被丢弃' => ['', 'a.png?x=.txt', 'image/png'],
            '含空格不是合法 URI，整串当文件名' => ['', 'a b.png', 'image/png'],
            '%XX 按 UTF-8 解码后取最后一段' => ['', 'a%2Fb.png', 'image/png'],
            '非法的 % 转义不是合法 URI，整串当文件名' => ['', 'a%zz.png', 'image/png'],
            'scheme 不透明 URI 没有 path，文件名线索失效' => ['', 'a:b.png', FileTypes::OCTET_STREAM],
        ];
        foreach ($cases as $title => [$data, $file, $want]) {
            self::assertSame($want, FileTypes::detect($data, $file), $title);
        }
        self::assertSame(FileTypes::OCTET_STREAM, FileTypes::detectByName("   \u{3000}"));
        self::assertSame(FileTypes::OCTET_STREAM, FileTypes::detectByName(''));
        self::assertSame(FileTypes::OCTET_STREAM, FileTypes::detectByName(null));
        self::assertTrue(FileTypes::isScriptable('image/svg+xml'));
        self::assertTrue(FileTypes::isScriptable('TEXT/HTML'));
        self::assertTrue(FileTypes::isScriptable('application/xhtml+xml'));
        self::assertFalse(FileTypes::isScriptable('application/vnd.openxmlformats-officedocument.wordprocessingml.document'));
    }

    /**
     * 流式识别要读头部：读到的头部与直接 detect 一致，流位置前进，调用方 rewind 后可读到完整内容。
     */
    public function testDetectStreamReadsHead(): void
    {
        $png = "\x89PNG\r\n\x1A\n";
        $big = $png . str_repeat('x', 600 * 1024);
        foreach ([0, 1, strlen($png), 1000, FileTypes::DETECT_LIMIT - 1, FileTypes::DETECT_LIMIT, FileTypes::DETECT_LIMIT + 1, strlen($big)] as $size) {
            $data = substr($big, 0, $size);
            $stream = fopen('php://memory', 'w+b');
            self::assertNotFalse($stream);
            fwrite($stream, $data);
            rewind($stream);
            self::assertSame(FileTypes::detect($data, null), FileTypes::detectStream($stream, null), 'size=' . $size);
            self::assertSame(min($size, FileTypes::DETECT_LIMIT), ftell($stream));
            rewind($stream);
            self::assertSame($data, stream_get_contents($stream));
            fclose($stream);
        }
        $stream = fopen('php://memory', 'w+b');
        self::assertNotFalse($stream);
        fwrite($stream, 'hello');
        rewind($stream);
        self::assertSame('text/csv', FileTypes::detectStream($stream, 'a.csv'));
        fclose($stream);
    }
}
