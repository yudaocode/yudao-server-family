<?php

declare(strict_types=1);

namespace app\framework\excel;

/**
 * Java ExcelUtils#read(file, head)：同 Fesod ExcelTypeEnum 按文件头识别 XLSX、XLS，不看文件名，其它内容都按 CSV 读。
 * 不支持 XLS（BIFF）。
 */
final class ExcelReader
{
    private const string XLSX_MAGIC = "PK\x03\x04";
    private const string XLS_MAGIC = "\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1";

    /**
     * 内容为空时返回空列表；无法解析时整体报错，调用方在解析成功之后才写库。
     *
     * @return list<Row>
     */
    public static function read(string $content): array
    {
        return match (true) {
            $content === '' => [],
            str_starts_with($content, self::XLSX_MAGIC) => XlsxReader::read($content),
            str_starts_with($content, self::XLS_MAGIC) => throw new ExcelException('不支持 xls（BIFF）格式的 Excel 文件'),
            default => CsvReader::read($content),
        };
    }
}
