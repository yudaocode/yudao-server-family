<?php

declare(strict_types=1);

namespace tests\Unit\infra\file\filetype;

use app\infra\file\filetype\XmlRootExtractor;
use PHPUnit\Framework\TestCase;

/**
 * XmlRootExtractor：小片段在 JDK 内置 Xerces 下的根元素，`{命名空间}本地名` 或 NULL。
 */
final class XmlRootExtractorTest extends TestCase
{
    public function testMatchesXerces(): void
    {
        $rows = Fixtures::tsv('xml_root_cases.tsv');
        $failures = [];
        foreach ($rows as $row) {
            $src = strtr($row[1], ['\n' => "\n", '\t' => "\t", '\u0001' => "\x01", '\ufeff' => "\u{FEFF}"]);
            $root = XmlRootExtractor::extract($src);
            $got = $root === null ? 'NULL' : '{' . $root[0] . '}' . $root[1];
            if ($got !== $row[0]) {
                $failures[] = sprintf('extract(%s) = %s，Xerces 为 %s', $row[1], $got, $row[0]);
            }
        }
        self::assertSame([], array_slice($failures, 0, 40), sprintf('共 %d 条用例，不一致 %d', count($rows), count($failures)));
        self::assertGreaterThan(50, count($rows));
    }
}
