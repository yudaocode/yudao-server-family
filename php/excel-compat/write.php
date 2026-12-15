<?php

declare(strict_types=1);

/*
 * Excel 选型取证（不是生产依赖，生产选库仍待定）：用 PhpSpreadsheet 或 OpenSpout 写出登录日志导出的同一行，与固定
 * Java 9be291b8 写出的 login-log.xlsx（POI 逐格结果 login-log.cells.json、响应头 login-log.headers.json）比较。
 *
 * 照 Java LoginLogController#exportLoginLog 的写出调用：ExcelUtils.write(response, "登录日志.xls", "数据列表",
 * LoginLogRespVO.class, list)。
 * - 工作表「数据列表」，列按 LoginLogRespVO 带 @ExcelProperty 的字段顺序（@ExcelIgnoreUnannotated）：日志主键、日志类型、
 *   用户账号、登录结果、登录 IP、浏览器 UA、登录时间。
 * - 日志主键（Long）：ExcelUtils 登记的 LongStringConverter 写成文本，不经数值（9007199254740993 超出 double 精确范围）；
 *   其余字符串一律按文本单元格写，不让库把数字样子的文本转成数值、把 `=` 开头的文本当公式。
 * - 日志类型、登录结果：DictConvert 按字典 system_login_type、system_login_result 写标签（这里是种子 SQL 的标签）。
 * - 登录时间（LocalDateTime）：Fesod 写成日期序列数（数值单元格），格式 `yyyy-MM-dd HH:mm:ss`；序列数由库换算
 *   （两库都取对象的本地年月日时分秒，同 LocalDateTime 不带时区）。
 * - 表头样式照 Fesod 默认表头：宋体 14 号加粗、实心填充 GREY_25_PERCENT（调色板 22，两个库只能写 RGB，写同色的
 *   FFC0C0C0）、四边细线、水平垂直居中并换行；内容单元格 Calibri 11；缺省行高 15。
 * - 列宽照 ColumnWidthMatchStyleStrategy：表头与各行单元格文本的 UTF-8 字节数加 2，取最大，上限 255；日期按
 *   LocalDateTime#toString。
 * - 响应头：Content-Disposition 为 `attachment;filename=` 加 URLEncoder.encode(文件名, UTF-8)，Content-Type 为
 *   `application/vnd.ms-excel;charset=UTF-8`（文件名是 .xls，内容是 XLSX，同 Java）。
 *
 * 用法：php write.php <phpspreadsheet|openspout> <输出 xlsx> <输出响应头 json>
 */

require __DIR__ . '/vendor/autoload.php';

use OpenSpout\Common\Entity\Cell\DateTimeCell;
use OpenSpout\Common\Entity\Cell\StringCell;
use OpenSpout\Common\Entity\Row;
use OpenSpout\Common\Entity\Style\Border as SpoutBorder;
use OpenSpout\Common\Entity\Style\BorderName;
use OpenSpout\Common\Entity\Style\BorderPart;
use OpenSpout\Common\Entity\Style\BorderStyle;
use OpenSpout\Common\Entity\Style\BorderWidth;
use OpenSpout\Common\Entity\Style\CellAlignment;
use OpenSpout\Common\Entity\Style\CellVerticalAlignment;
use OpenSpout\Common\Entity\Style\Style;
use PhpOffice\PhpSpreadsheet\Cell\DataType;
use PhpOffice\PhpSpreadsheet\Shared\Date;
use PhpOffice\PhpSpreadsheet\Spreadsheet;
use PhpOffice\PhpSpreadsheet\Style\Alignment;
use PhpOffice\PhpSpreadsheet\Style\Border;
use PhpOffice\PhpSpreadsheet\Style\Fill;

const FILENAME = '登录日志.xls';
const SHEET = '数据列表';
const HEADS = ['日志主键', '日志类型', '用户账号', '登录结果', '登录 IP', '浏览器 UA', '登录时间'];
const DATE_FORMAT = 'yyyy-MM-dd HH:mm:ss';
// 种子 SQL 的字典标签（system_dict_data）
const LOGIN_TYPE = [100 => '账号登录', 101 => '社交登录', 103 => '短信登录', 105 => '扫码登录', 200 => '主动登出', 202 => '强制登出'];
const LOGIN_RESULT = [0 => '成功', 10 => '账号或密码不正确', 20 => '用户被禁用', 30 => '验证码不存在', 31 => '验证码不正确',
    100 => '未知异常'];

[$library, $file, $headersFile] = [$argv[1] ?? '', $argv[2] ?? '', $argv[3] ?? ''];
if ($file === '' || $headersFile === '') {
    throw new InvalidArgumentException('用法：php write.php <phpspreadsheet|openspout> <xlsx> <headers.json>');
}

// 与 Java 样例相同的一行（README「登录日志导出」：文本长编号、账号登录、失败原因与闰日时间）
$logs = [[
    'id' => 9007199254740993,
    'logType' => 100,
    'username' => 'excel-test',
    'result' => 10,
    'userIp' => '127.0.0.1',
    'userAgent' => 'Family Excel Test',
    'createTime' => new DateTimeImmutable('2024-02-29 12:34:56', new DateTimeZone('Asia/Shanghai')),
]];
$rows = array_map(static fn(array $log): array => [
    (string) $log['id'],
    LOGIN_TYPE[$log['logType']] ?? '',
    $log['username'],
    LOGIN_RESULT[$log['result']] ?? '',
    $log['userIp'],
    $log['userAgent'],
    $log['createTime'],
], $logs);
$widths = columnWidths($rows);

match ($library) {
    'phpspreadsheet' => writeWithPhpSpreadsheet($file, $rows, $widths),
    'openspout' => writeWithOpenSpout($file, $rows, $widths),
    default => throw new InvalidArgumentException('library: phpspreadsheet | openspout'),
};
file_put_contents($headersFile, json_encode([
    'Content-Disposition' => 'attachment;filename=' . javaUrlEncode(FILENAME),
    'contentType' => 'application/vnd.ms-excel;charset=UTF-8',
], JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT | JSON_THROW_ON_ERROR) . "\n");

/**
 * ColumnWidthMatchStyleStrategy：UTF-8 字节数加 2，取最大，上限 255。
 *
 * @param list<list<string|DateTimeImmutable>> $rows
 * @return list<int>
 */
function columnWidths(array $rows): array
{
    $widths = array_map(static fn(string $head): int => min(strlen($head) + 2, 255), HEADS);
    foreach ($rows as $row) {
        foreach ($row as $index => $value) {
            $text = $value instanceof DateTimeImmutable ? localDateTimeString($value) : $value;
            $widths[$index] = max($widths[$index], min(strlen($text) + 2, 255));
        }
    }

    return $widths;
}

/**
 * LocalDateTime#toString：秒与纳秒都为 0 时省略秒，纳秒按 3、6、9 位。
 */
function localDateTimeString(DateTimeImmutable $value): string
{
    $text = $value->format('Y-m-d\TH:i');
    $micro = (int) $value->format('u');
    if ((int) $value->format('s') === 0 && $micro === 0) {
        return $text;
    }
    $text .= $value->format(':s');
    if ($micro === 0) {
        return $text;
    }

    return $text . ($micro % 1000 === 0 ? '.' . sprintf('%03d', intdiv($micro, 1000)) : '.' . sprintf('%06d', $micro));
}

/**
 * URLEncoder.encode(text, UTF_8)：字母数字与 `.-*_` 原样，空格为 `+`，其余按 UTF-8 字节 %XX（同主工程 JavaLang::urlEncode）。
 */
function javaUrlEncode(string $text): string
{
    $out = '';
    foreach (str_split($text) as $c) {
        $out .= match (true) {
            ctype_alnum($c), in_array($c, ['.', '-', '*', '_'], true) => $c,
            $c === ' ' => '+',
            default => sprintf('%%%02X', ord($c)),
        };
    }

    return $out;
}

/**
 * @param list<list<string|DateTimeImmutable>> $rows
 * @param list<int> $widths
 */
function writeWithPhpSpreadsheet(string $file, array $rows, array $widths): void
{
    $book = new Spreadsheet();
    $sheet = $book->getActiveSheet();
    $sheet->setTitle(SHEET);
    // Fesod 写 sheetFormatPr defaultRowHeight 15.0；PhpSpreadsheet 缺省按字体算成 14.4
    $sheet->getDefaultRowDimension()->setRowHeight(15);
    foreach (HEADS as $index => $head) {
        $sheet->setCellValueExplicit([$index + 1, 1], $head, DataType::TYPE_STRING);
    }
    $sheet->getStyle('A1:G1')->applyFromArray([
        'font' => ['name' => '宋体', 'size' => 14, 'bold' => true],
        // 不用 Color::indexedColor(22)：PhpSpreadsheet 的调色板下标从 1（黑）起，与 OOXML 的 indexed 不同，22 是 FF8080
        'fill' => ['fillType' => Fill::FILL_SOLID, 'startColor' => ['argb' => 'FFC0C0C0']],
        'borders' => ['allBorders' => ['borderStyle' => Border::BORDER_THIN]],
        'alignment' => ['horizontal' => Alignment::HORIZONTAL_CENTER, 'vertical' => Alignment::VERTICAL_CENTER,
            'wrapText' => true],
    ]);
    foreach ($rows as $offset => $row) {
        $rowNumber = $offset + 2;
        foreach ($row as $index => $value) {
            if ($value instanceof DateTimeImmutable) {
                $sheet->setCellValueExplicit([$index + 1, $rowNumber], Date::dateTimeToExcel($value), DataType::TYPE_NUMERIC);
                $sheet->getStyle([$index + 1, $rowNumber])->getNumberFormat()->setFormatCode(DATE_FORMAT);
            } else {
                // 显式文本：不转数值、不当公式
                $sheet->setCellValueExplicit([$index + 1, $rowNumber], $value, DataType::TYPE_STRING);
            }
        }
    }
    foreach ($widths as $index => $width) {
        $sheet->getColumnDimensionByColumn($index + 1)->setWidth($width);
    }
    PhpOffice\PhpSpreadsheet\IOFactory::createWriter($book, 'Xlsx')->save($file);
}

/**
 * @param list<list<string|DateTimeImmutable>> $rows
 * @param list<int> $widths
 */
function writeWithOpenSpout(string $file, array $rows, array $widths): void
{
    // Fesod 写 sheetFormatPr defaultRowHeight 15.0。OpenSpout 把数值与日期序列数直接拼进 <v>，浮点转字符串按 ini
    // precision（缺省 14 位：45351.524259259），run.sh 另以 precision=-1（最短往返表示，同 Java Double.toString 的值）运行
    $options = new OpenSpout\Writer\XLSX\Options(DEFAULT_ROW_HEIGHT: 15.0);
    foreach ($widths as $index => $width) {
        $options->setColumnWidth($width, $index + 1);
    }
    $thin = static fn(BorderName $name): BorderPart => new BorderPart($name, width: BorderWidth::THIN, style: BorderStyle::SOLID);
    $head = new Style(
        fontBold: true,
        fontSize: 14,
        fontName: '宋体',
        cellAlignment: CellAlignment::CENTER,
        cellVerticalAlignment: CellVerticalAlignment::CENTER,
        shouldWrapText: true,
        backgroundColor: 'C0C0C0',
        border: new SpoutBorder($thin(BorderName::LEFT), $thin(BorderName::RIGHT), $thin(BorderName::TOP), $thin(BorderName::BOTTOM)),
    );
    // OpenSpout 缺省字体是 Calibri 12，内容单元格显式写 Calibri 11
    $content = new Style(fontSize: 11, fontName: 'Calibri');
    $date = new Style(fontSize: 11, fontName: 'Calibri', format: DATE_FORMAT);
    $writer = new OpenSpout\Writer\XLSX\Writer($options);
    $writer->openToFile($file);
    $writer->getCurrentSheet()->setName(SHEET);
    $writer->addRow(new Row(array_map(static fn(string $title): StringCell => new StringCell($title, $head), HEADS)));
    foreach ($rows as $row) {
        // 显式 StringCell：不转数值、不当公式（Cell::fromValue 会把 `=` 开头的文本当公式）
        $writer->addRow(new Row(array_map(static fn(string|DateTimeImmutable $value): StringCell|DateTimeCell =>
            $value instanceof DateTimeImmutable ? new DateTimeCell($value, $date) : new StringCell($value, $content), $row)));
    }
    $writer->close();
}
