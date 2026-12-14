<?php

declare(strict_types=1);

/*
 * Excel 选型取证：用 PhpSpreadsheet 或 OpenSpout 读取用户导入工作簿，按 Java ExcelUtils.read(MultipartFile,
 * UserImportExcelVO.class) 的规则转成行（Fesod 读取全部工作表；首行是表头，按表头文字对应字段；单元格取文本后 trim，
 * 整行为空跳过；部门编号转 Long，非整数报错；性别、状态按字典标签取值：男 1、女 2，开启 0、关闭 1，找不到为 null；
 * 空值为 null）。读取规则是这里自己写的，两个库只负责取出单元格。
 *
 * 用法：php read.php <phpspreadsheet|openspout> <xlsx>；输出 {"library", "version", "rows"} JSON。
 */

require __DIR__ . '/vendor/autoload.php';

const FIELDS = ['登录名称' => 'username', '用户名称' => 'nickname', '部门编号' => 'deptId', '用户邮箱' => 'email',
    '手机号码' => 'mobile', '用户性别' => 'sex', '账号状态' => 'status'];
const DICT = ['sex' => ['男' => 1, '女' => 2], 'status' => ['开启' => 0, '关闭' => 1]];

[$library, $file] = [$argv[1] ?? '', $argv[2] ?? ''];
$sheets = match ($library) {
    'phpspreadsheet' => readWithPhpSpreadsheet($file),
    'openspout' => readWithOpenSpout($file),
    default => throw new InvalidArgumentException('library: phpspreadsheet | openspout'),
};
$rows = [];
foreach ($sheets as $sheet) {
    array_push($rows, ...toUserRows($sheet));
}
$package = $library === 'phpspreadsheet' ? 'phpoffice/phpspreadsheet' : 'openspout/openspout';
echo json_encode(['library' => $package, 'version' => Composer\InstalledVersions::getPrettyVersion($package), 'rows' => $rows],
    JSON_UNESCAPED_UNICODE | JSON_PRETTY_PRINT | JSON_THROW_ON_ERROR), "\n";

/**
 * @return list<list<list<string>>> 工作表 → 行 → 单元格文本
 */
function readWithPhpSpreadsheet(string $file): array
{
    $reader = PhpOffice\PhpSpreadsheet\IOFactory::createReader('Xlsx');
    $reader->setReadDataOnly(true);
    $book = $reader->load($file);
    $sheets = [];
    foreach ($book->getWorksheetIterator() as $sheet) {
        $rows = [];
        foreach ($sheet->toArray(null, false, false, false) as $row) {
            $rows[] = array_map(static fn(mixed $value): string => cellText($value), $row);
        }
        $sheets[] = $rows;
    }

    return $sheets;
}

/**
 * @return list<list<list<string>>>
 */
function readWithOpenSpout(string $file): array
{
    $reader = new OpenSpout\Reader\XLSX\Reader();
    $reader->open($file);
    $sheets = [];
    foreach ($reader->getSheetIterator() as $sheet) {
        $rows = [];
        foreach ($sheet->getRowIterator() as $row) {
            // 键是列序号，空单元格可能缺键；富文本是 TextRun 列表
            $rows[] = array_map(static fn(mixed $value): string => cellText($value), $row->toArray());
        }
        $sheets[] = $rows;
    }
    $reader->close();

    return $sheets;
}

function cellText(mixed $value): string
{
    return match (true) {
        $value === null => '',
        is_bool($value) => $value ? 'TRUE' : 'FALSE',
        is_float($value) && floor($value) === $value && abs($value) < 1e15 => (string) (int) $value,
        $value instanceof DateTimeInterface => $value->format('Y-m-d H:i:s'),
        is_array($value) => implode('', array_map(static fn(object $run): string => (string) $run->text, $value)),
        default => (string) $value,
    };
}

/**
 * @param list<list<string>> $sheet
 * @return list<array<string, int|string|null>>
 */
function toUserRows(array $sheet): array
{
    if ($sheet === []) {
        return [];
    }
    $columns = [];
    foreach ($sheet[0] as $index => $title) {
        if (isset(FIELDS[trim($title)])) {
            $columns[$index] = FIELDS[trim($title)];
        }
    }
    $rows = [];
    foreach (array_slice($sheet, 1) as $cells) {
        $cells = array_map('trim', $cells);
        if (implode('', $cells) === '') {
            continue;
        }
        $row = array_fill_keys(array_values(FIELDS), null);
        foreach ($columns as $index => $field) {
            $text = $cells[$index] ?? '';
            if ($text === '') {
                continue;
            }
            $row[$field] = match ($field) {
                'deptId' => preg_match('/^-?\d+$/', $text) === 1 ? (int) $text : throw new UnexpectedValueException('部门编号不是整数：' . $text),
                'sex', 'status' => DICT[$field][$text] ?? null,
                default => $text,
            };
        }
        $rows[] = $row;
    }

    return $rows;
}
