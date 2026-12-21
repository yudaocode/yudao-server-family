<?php

declare(strict_types=1);

namespace app\framework\excel;

use app\framework\excel\enums\CellKind;

/**
 * 一个工作表的表头与数据，对应 Java ExcelUtils#write 的 sheetName、head、data；生成 XLSX（Apache Fesod Sheet 的输出）。
 *
 * 文件是 XLSX，文件名沿用 Java 的 `.xls`；只有一个工作表、一行表头：
 * - 表头样式同 Fesod DefaultStyle：宋体 14 号加粗、25% 灰（POI 索引色 22）实心填充、细边框、水平垂直居中、自动换行；
 *   内容单元格没有样式，日期另用数字格式 `yyyy-MM-dd HH:mm:ss`；
 * - 列宽同 ColumnWidthMatchStyleStrategy：表头与各单元格的 UTF-8 字节数加 2 取最大，上限 255；数值按 BigDecimal#toString、
 *   日期按 LocalDateTime#toString 计长度。
 */
final class Sheet
{
    /** ColumnWidthMatchStyleStrategy.MAX_COLUMN_WIDTH。 */
    private const int MAX_COLUMN_WIDTH = 255;
    /** POI SpreadsheetVersion.EXCEL2007#getMaxTextLength：超过时 POI 抛 IllegalArgumentException。 */
    private const int MAX_CELL_LENGTH = 32767;
    /** 样式编号（styles.xml 的 cellXfs 下标）。 */
    private const int STYLE_HEADER = 1;
    private const int STYLE_DATE_TIME = 2;

    private const string XML_HEADER = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' . "\n";

    /** @var list<list<Cell>> */
    private array $rows = [];

    /**
     * @param list<string> $headers
     */
    public function __construct(
        public readonly string $name,
        public readonly array $headers,
    ) {}

    /**
     * 追加一行，列数必须与表头相同。
     */
    public function add(Cell ...$cells): void
    {
        if (count($cells) !== count($this->headers)) {
            throw new \InvalidArgumentException(sprintf('Excel 行有 %d 列，表头有 %d 列', count($cells), count($this->headers)));
        }
        $this->rows[] = array_values($cells);
    }

    /**
     * 生成 XLSX 文件的字节。单元格文本超过 32767 个字符时报错（POI 同样抛异常，响应为系统异常）。
     */
    public function xlsx(): string
    {
        $shared = [];
        $sheetXml = $this->sheetXml($shared);
        $sharedXml = self::XML_HEADER . sprintf('<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="%1$d" uniqueCount="%1$d">', count($shared));
        foreach (array_keys($shared) as $value) {
            $sharedXml .= '<si><t xml:space="preserve">' . self::escapeText((string) $value) . '</t></si>';
        }
        $sharedXml .= '</sst>';

        return ZipWriter::build([
            '[Content_Types].xml' => self::CONTENT_TYPES_XML,
            '_rels/.rels' => self::ROOT_RELS_XML,
            'xl/workbook.xml' => $this->workbookXml(),
            'xl/_rels/workbook.xml.rels' => self::WORKBOOK_RELS_XML,
            'xl/styles.xml' => self::STYLES_XML,
            'xl/sharedStrings.xml' => $sharedXml,
            'xl/worksheets/sheet1.xml' => $sheetXml,
        ]);
    }

    /**
     * @param array<string, int> $shared 共享字符串：值 → 下标（按首次出现的顺序）
     */
    private function sheetXml(array &$shared): string
    {
        $columnCount = count($this->headers);
        $widths = array_fill(0, $columnCount, 0);
        $data = '';
        $header = array_map(Cell::text(...), $this->headers);
        $data .= $this->rowXml(1, $header, true, $widths, $shared);
        foreach ($this->rows as $index => $row) {
            $data .= $this->rowXml($index + 2, $row, false, $widths, $shared);
        }

        $out = self::XML_HEADER . '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">';
        if ($columnCount > 0) {
            $out .= sprintf('<dimension ref="A1:%s%d"/>', self::columnName($columnCount - 1), count($this->rows) + 1);
        }
        $out .= '<sheetViews><sheetView workbookViewId="0"/></sheetViews><sheetFormatPr defaultRowHeight="15"/>';
        if ($columnCount > 0) {
            $out .= '<cols>';
            foreach ($widths as $column => $width) {
                $out .= sprintf('<col min="%1$d" max="%1$d" width="%2$d" customWidth="1"/>', $column + 1, $width);
            }
            $out .= '</cols>';
        }

        return $out . '<sheetData>' . $data . '</sheetData></worksheet>';
    }

    /**
     * @param list<Cell> $cells
     * @param array<int, int> $widths
     * @param array<string, int> $shared
     */
    private function rowXml(int $row, array $cells, bool $header, array &$widths, array &$shared): string
    {
        $xml = sprintf('<row r="%d">', $row);
        foreach ($cells as $column => $cell) {
            $width = self::width($cell);
            if ($width !== null) {
                $widths[$column] = max($widths[$column], min($width + 2, self::MAX_COLUMN_WIDTH));
            }
            $ref = self::columnName($column) . $row;
            switch ($cell->kind) {
                case CellKind::TEXT:
                    if (intdiv(strlen(mb_convert_encoding($cell->text, 'UTF-16LE', 'UTF-8')), 2) > self::MAX_CELL_LENGTH) {
                        throw new ExcelException(sprintf('Excel 单元格 %s 的文本超过 %d 个字符', $ref, self::MAX_CELL_LENGTH));
                    }
                    $style = $header ? sprintf(' s="%d"', self::STYLE_HEADER) : '';
                    if (!isset($shared[$cell->text])) {
                        $shared[$cell->text] = count($shared);
                    }
                    $xml .= sprintf('<c r="%s"%s t="s"><v>%d</v></c>', $ref, $style, $shared[$cell->text]);
                    break;
                case CellKind::NUMBER:
                    $xml .= sprintf('<c r="%s"><v>%s</v></c>', $ref, $cell->number);
                    break;
                case CellKind::BOOLEAN:
                    $xml .= sprintf('<c r="%s" t="b"><v>%d</v></c>', $ref, $cell->number);
                    break;
                case CellKind::DATE_TIME:
                    $xml .= sprintf('<c r="%s" s="%d"><v>%s</v></c>', $ref, self::STYLE_DATE_TIME, self::formatSerial(self::excelSerial($cell->time ?? throw new \LogicException('日期单元格没有时间'))));
                    break;
                case CellKind::EMPTY:
                    break;
            }
        }

        return $xml . '</row>';
    }

    /**
     * 参与列宽计算的 UTF-8 字节数；空单元格不参与。
     */
    private static function width(Cell $cell): ?int
    {
        return match ($cell->kind) {
            CellKind::TEXT => strlen($cell->text),
            CellKind::NUMBER => strlen((string) $cell->number),
            CellKind::DATE_TIME => strlen(self::javaLocalDateTime($cell->time ?? throw new \LogicException('日期单元格没有时间'))),
            CellKind::EMPTY, CellKind::BOOLEAN => null,
        };
    }

    /**
     * LocalDateTime#toString：秒与纳秒都为 0 时省略秒，纳秒按 3、6、9 位输出（PHP 只有微秒，故最多 6 位）。
     */
    public static function javaLocalDateTime(\DateTimeInterface $value): string
    {
        $text = $value->format('Y-m-d\TH:i');
        $micros = (int) $value->format('u');
        $second = (int) $value->format('s');
        if ($second === 0 && $micros === 0) {
            return $text;
        }
        $text .= sprintf(':%02d', $second);
        if ($micros === 0) {
            return $text;
        }
        if ($micros % 1000 === 0) {
            return $text . sprintf('.%03d', intdiv($micros, 1000));
        }

        return $text . sprintf('.%06d', $micros);
    }

    /**
     * POI DateUtil#getExcelDate（1900 日期系统）：墙上时间距 1899-12-30 的天数，时间部分精确到毫秒。
     */
    public static function excelSerial(\DateTimeInterface $value): float
    {
        $midnight = gmmktime(0, 0, 0, (int) $value->format('n'), (int) $value->format('j'), (int) $value->format('Y'));
        $days = intdiv($midnight - gmmktime(0, 0, 0, 12, 30, 1899), 86400);
        $millis = (((int) $value->format('G') * 60 + (int) $value->format('i')) * 60 + (int) $value->format('s')) * 1000 + intdiv((int) $value->format('u'), 1000);

        return $days + $millis / 86_400_000;
    }

    /**
     * 最短的往返十进制表示（同 Go strconv.FormatFloat(x, 'f', -1, 64)）；整数不带小数点。
     */
    private static function formatSerial(float $serial): string
    {
        if ($serial === floor($serial)) {
            return (string) (int) $serial;
        }

        // serialize_precision = -1（PHP 默认）时 json_encode 输出最短的往返表示；日期序列号在 1 到 3 百万之间，不会出现指数形式
        $text = json_encode($serial);
        if ($text === false) {
            throw new ExcelException('日期序列号无法编码');
        }

        return $text;
    }

    /**
     * 列下标（从 0 开始）转列名：0 → A，26 → AA。
     */
    public static function columnName(int $index): string
    {
        $name = '';
        while ($index >= 0) {
            $name = chr(ord('A') + $index % 26) . $name;
            $index = intdiv($index, 26) - 1;
        }

        return $name;
    }

    /**
     * XML 转义；XML 1.0 不允许的控制字符按 OOXML 的 `_xHHHH_` 写出（POI 同样如此），文本里原有的 `_xHHHH_` 写成
     * `_x005F_xHHHH_`，读取时还原为原文。
     */
    public static function escapeText(string $value): string
    {
        $value = mb_scrub($value, 'UTF-8');
        // 先处理原文里的 `_xHHHH_`，后面生成的转义不会再被处理
        $value = preg_replace('/_(?=x[0-9A-Fa-f]{4}_)/', '_x005F_', $value) ?? $value;
        $value = strtr($value, ['&' => '&amp;', '<' => '&lt;', '>' => '&gt;']);

        return preg_replace_callback(
            '/[\x00-\x08\x0B\x0C\x0E-\x1F]|\xEF\xBF[\xBE\xBF]/',
            static fn(array $m): string => sprintf('_x%04X_', strlen($m[0]) === 1 ? ord($m[0]) : (ord($m[0][2]) === 0xBE ? 0xFFFE : 0xFFFF)),
            $value,
        ) ?? $value;
    }

    private static function escapeAttr(string $value): string
    {
        return strtr($value, ['&' => '&amp;', '<' => '&lt;', '>' => '&gt;', '"' => '&quot;']);
    }

    private function workbookXml(): string
    {
        return self::XML_HEADER . '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            . 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="'
            . self::escapeAttr($this->name) . '" sheetId="1" r:id="rId1"/></sheets></workbook>';
    }

    private const string CONTENT_TYPES_XML = self::XML_HEADER . '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        . '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        . '<Default Extension="xml" ContentType="application/xml"/>'
        . '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        . '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        . '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        . '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        . '</Types>';

    public const string ROOT_RELS_XML = self::XML_HEADER . '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        . '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        . '</Relationships>';

    private const string WORKBOOK_RELS_XML = self::XML_HEADER . '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        . '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        . '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        . '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        . '</Relationships>';

    /** cellXfs：0 默认，1 表头（Fesod DefaultStyle#headCellStyle），2 日期（yyyy-MM-dd HH:mm:ss）。 */
    private const string STYLES_XML = self::XML_HEADER . '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        . '<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy\-mm\-dd\ hh:mm:ss"/></numFmts>'
        . '<fonts count="2"><font><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
        . '<font><b/><sz val="14"/><name val="宋体"/></font></fonts>'
        . '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
        . '<fill><patternFill patternType="solid"><fgColor indexed="22"/></patternFill></fill></fills>'
        . '<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>'
        . '<border><left style="thin"><color indexed="8"/></left><right style="thin"><color indexed="8"/></right>'
        . '<top style="thin"><color indexed="8"/></top><bottom style="thin"><color indexed="8"/></bottom><diagonal/></border></borders>'
        . '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        . '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        . '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1">'
        . '<alignment horizontal="center" vertical="center" wrapText="1"/><protection locked="1"/></xf>'
        . '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
        . '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        . '</styleSheet>';
}
