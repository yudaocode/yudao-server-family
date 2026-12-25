<?php

declare(strict_types=1);

namespace app\framework\excel;

use app\framework\excel\enums\ValueKind;
use app\framework\web\binding\SpringNumbers;
use app\framework\web\Charsets;

/**
 * Fesod 2.1.0 读取 CSV（CsvExcelReadExecutor），解析规则为 commons-csv 1.14.1 的 CSVFormat.DEFAULT。PHP 自带的 fgetcsv、
 * str_getcsv 对引号与换行的规则不同，不能代替。
 */
final class CsvReader
{
    private const string BOM = "\u{FEFF}";

    /**
     * 按 UTF-8 解码（Java 取 JVM 默认字符集），开头的 BOM 跳过，第一条记录为表头。单元格都是文本：全是空白时为空单元格，否则
     * 按 String#trim 去首尾空白，只剩控制字符时得到空串。与工作表不同，全是空单元格的行（如 `,,`）也算一行数据。
     *
     * @return list<Row>
     */
    public static function read(string $content): array
    {
        if (str_starts_with($content, self::BOM)) {
            $content = substr($content, strlen(self::BOM));
        }
        $empty = new CellValue();
        $columns = null;
        $rows = [];
        foreach (self::records(Charsets::decodeUtf8($content)) as $record) {
            $cells = [];
            foreach ($record as $value) {
                $cells[] = SpringNumbers::hasText($value) ? new CellValue(ValueKind::STRING, trim($value, "\x00..\x20")) : $empty;
            }
            if ($columns === null) {
                $columns = Row::columns($cells);
            } else {
                $rows[] = new Row($columns, $cells);
            }
        }

        return $rows;
    }

    /**
     * 逐条读取记录：逗号分隔，CR、LF、CRLF 都是换行，空行不算记录。双引号没有配对时丢弃这条记录、正常结束（Fesod
     * isBenignCsvParseException）。
     *
     * @return \Generator<int, list<string>>
     */
    private static function records(string $text): \Generator
    {
        $length = strlen($text);
        $pos = 0;
        while (true) {
            $pos += strspn($text, "\r\n", $pos);
            if ($pos >= $length) {
                return;
            }
            $record = [];
            do {
                if ($pos < $length && $text[$pos] === '"') {
                    $value = self::quoted($text, $pos);
                    if ($value === null) {
                        return;
                    }
                } else {
                    $size = strcspn($text, ",\r\n", $pos);
                    $value = substr($text, $pos, $size);
                    $pos += $size;
                }
                $record[] = $value;
                $more = $pos < $length && $text[$pos] === ',';
                if ($more) {
                    $pos++;
                }
            } while ($more);

            yield $record;
        }
    }

    /**
     * 以双引号开头的字段：到配对的双引号结束，`""` 表示一个双引号，其间可以有逗号和换行；结束后到分隔符之前只能是空白，否则
     * 报错。没有配对的双引号时为 null。pos 移到字段之后的分隔符。
     */
    private static function quoted(string $text, int &$pos): ?string
    {
        $value = '';
        $pos++;
        while (true) {
            $quote = strpos($text, '"', $pos);
            if ($quote === false) {
                return null;
            }
            $value .= substr($text, $pos, $quote - $pos);
            $pos = $quote + 1;
            if (($text[$pos] ?? '') !== '"') {
                break;
            }
            $value .= '"';
            $pos++;
        }
        $size = strcspn($text, ",\r\n", $pos);
        if (SpringNumbers::hasText(substr($text, $pos, $size))) {
            throw new ExcelException(sprintf('CSV 第 %d 个字节处，双引号之后有多余字符', $pos));
        }
        $pos += $size;

        return $value;
    }
}
