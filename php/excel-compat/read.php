<?php

declare(strict_types=1);

/*
 * Excel 选型取证：用 PhpSpreadsheet 或 OpenSpout 读取用户导入工作簿，按 Java ExcelUtils.read(MultipartFile,
 * UserImportExcelVO.class) 的规则转成行（Fesod 读取全部工作表；首行是表头，按表头文字对应字段；单元格取文本后 trim，
 * 整行为空跳过；性别、状态按字典标签取值：男 1、女 2，开启 0、关闭 1，找不到为 null；空值为 null）。读取规则是这里
 * 自己写的，两个库只负责取出单元格（保留单元格的原始类型）。
 *
 * 部门编号（Long）按单元格类型分开（c5f5716 复核，固定 Java 9be291b8 实跑 16、17 位样例）：数值单元格按十进制 15 位
 * 有效数字、HALF_UP 舍入后取整（9123456789012345 → 9123456789012350，31234567890123446 → 31234567890123400）；文本
 * 单元格 trim 后按十进制整数精确转换（两例都原样保留），非整数报错。数值单元格舍入后仍带小数时 Java 的行为未对照，
 * 这里报错；库给出浮点数时按最短往返的十进制写法舍入（整数文本两个库都给精确的 int）。文本里的小数、指数写法（如
 * `1.5`、`1E3`）复核指出 Java 经 BigDecimal 转换，未实跑对照，这里同样报错。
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
 * @return list<list<array<int, mixed>>> 工作表 → 行 → 单元格原值
 */
function readWithPhpSpreadsheet(string $file): array
{
    $reader = PhpOffice\PhpSpreadsheet\IOFactory::createReader('Xlsx');
    $reader->setReadDataOnly(true);
    $book = $reader->load($file);
    $sheets = [];
    foreach ($book->getWorksheetIterator() as $sheet) {
        $sheets[] = $sheet->toArray(null, false, false, false);
    }

    return $sheets;
}

/**
 * @return list<list<array<int, mixed>>>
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
            $rows[] = $row->toArray();
        }
        $sheets[] = $rows;
    }
    $reader->close();

    return $sheets;
}

/**
 * 部门编号：数值单元格按 15 位有效数字 HALF_UP 舍入取整，文本单元格精确转换（见文件头）。
 */
function deptId(mixed $value): int
{
    if (is_int($value) || is_float($value)) {
        return roundedLong(is_int($value) ? (string) $value : shortestDecimal($value));
    }
    $text = trim(cellText($value));
    if (preg_match('/^(-?)0*(\d+)\z/', $text, $m) !== 1) {
        throw new UnexpectedValueException('部门编号不是整数：' . $text);
    }
    // 去掉前导零后比较，避免超出 long 的文本被 (int) 截成 PHP_INT_MAX
    $normalized = ($m[2] === '0' ? '' : $m[1]) . $m[2];

    return (string) (int) $normalized === $normalized
        ? (int) $normalized
        : throw new UnexpectedValueException('部门编号超出 long 范围：' . $text);
}

function shortestDecimal(float $value): string
{
    if (!is_finite($value)) {
        throw new UnexpectedValueException('部门编号不是有限数');
    }
    $previous = ini_set('serialize_precision', '-1');
    try {
        return var_export($value, true);
    } finally {
        ini_set('serialize_precision', (string) $previous);
    }
}

/**
 * BigDecimal(text).round(new MathContext(15, HALF_UP)) 后取整；舍入后带小数或超出 long 时报错。
 */
function roundedLong(string $text): int
{
    if (preg_match('/^(-?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?\z/', $text, $m) !== 1) {
        throw new UnexpectedValueException('无法解析的数值：' . $text);
    }
    $fraction = $m[3] ?? '';
    $digits = ltrim($m[2] . $fraction, '0');
    if ($digits === '') {
        return 0;
    }
    $exponent = (int) ($m[4] ?? '0') - strlen($fraction);
    if (strlen($digits) > 15) {
        $roundUp = $digits[15] >= '5';
        $exponent += strlen($digits) - 15;
        $digits = substr($digits, 0, 15);
        if ($roundUp) {
            $digits = (string) ((int) $digits + 1);
        }
    }
    if ($exponent < 0) {
        $kept = strlen($digits) + $exponent;
        if (trim(substr($digits, max($kept, 0)), '0') !== '') {
            throw new UnexpectedValueException('数值单元格舍入后带小数，Java 行为未对照：' . $text);
        }
        $digits = $kept > 0 ? substr($digits, 0, $kept) : '0';
    } else {
        $digits .= str_repeat('0', $exponent);
    }
    $signed = ($m[1] === '-' ? '-' : '') . $digits;
    if ((string) (int) $signed !== $signed) {
        throw new UnexpectedValueException('部门编号超出 long 范围：' . $text);
    }

    return (int) $signed;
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
 * @param list<array<int, mixed>> $sheet
 * @return list<array<string, int|string|null>>
 */
function toUserRows(array $sheet): array
{
    if ($sheet === []) {
        return [];
    }
    $columns = [];
    foreach ($sheet[0] as $index => $title) {
        $title = trim(cellText($title));
        if (isset(FIELDS[$title])) {
            $columns[$index] = FIELDS[$title];
        }
    }
    $rows = [];
    foreach (array_slice($sheet, 1) as $raw) {
        $cells = array_map(static fn(mixed $value): string => trim(cellText($value)), $raw);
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
                'deptId' => deptId($raw[$index]),
                'sex', 'status' => DICT[$field][$text] ?? null,
                default => $text,
            };
        }
        $rows[] = $row;
    }

    return $rows;
}
