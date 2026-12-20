<?php

declare(strict_types=1);

namespace tests\Unit\framework\excel;

use app\framework\excel\Sheet;
use app\framework\excel\ZipWriter;

/**
 * 测试用的手工工作簿：各工作表的 sheetData 内容按顺序给出（对应 Go excel_test.go 的 buildXLSX）。
 */
final class XlsxFixture
{
    private const string NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"';

    /**
     * @param list<string> $shared 共享字符串的 `<si>` 片段
     */
    public static function build(array $shared, string ...$sheets): string
    {
        $entries = ['_rels/.rels' => Sheet::ROOT_RELS_XML];
        $book = '<workbook ' . self::NS . ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>';
        $rels = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">';
        foreach (array_values($sheets) as $i => $data) {
            $n = (string) ($i + 1);
            $book .= '<sheet name="S' . $n . '" sheetId="' . $n . '" r:id="rId' . $n . '"/>';
            $rels .= '<Relationship Id="rId' . $n . '" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="/xl/worksheets/s' . $n . '.xml"/>';
            $entries['xl/worksheets/s' . $n . '.xml'] = '<worksheet ' . self::NS . '><sheetData>' . $data . '</sheetData></worksheet>';
        }
        $entries['xl/workbook.xml'] = $book . '</sheets></workbook>';
        $entries['xl/_rels/workbook.xml.rels'] = $rels . '</Relationships>';
        $entries['xl/sharedStrings.xml'] = '<sst ' . self::NS . '>' . implode('', $shared) . '</sst>';

        return ZipWriter::build($entries);
    }
}
