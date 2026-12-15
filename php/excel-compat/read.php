<?php

declare(strict_types=1);

/*
 * Excel 选型取证（不是生产依赖，生产选库仍待定）：用 PhpSpreadsheet 或 OpenSpout 读取用户导入工作簿，按 Java
 * ExcelUtils.read(MultipartFile, UserImportExcelVO.class) 的规则转成行（Fesod 读取全部工作表；首行是表头，按表头文字
 * 对应字段；单元格取文本后 trim，整行为空跳过；性别、状态按字典标签取值：男 1、女 2，开启 0、关闭 1，找不到为 null；
 * 空值为 null）。读取规则是这里自己写的，库只负责工作表、行与单元格的结构和普通文本。
 *
 * 原始单元格（f2e00d9 复核）：两个库交出的数值已经是 PHP int/float，公式单元格交出公式文本，科学计数法、末尾 `.0`
 * 与公式缓存都还原不了 Java 的结果。所以另从工作表 XML 读原始单元格（rawSheets：类型 `t`、`<v>` 原文、有无 `<f>`），
 * 按坐标与库的行列对应：
 * - 公式单元格一律用 XML 里的缓存值（`t="str"` 文本、`t="b"` 布尔、`t="e"` 错误、其余数值原文），没有缓存时为空，
 *   不用公式文本（Java Fesod 读缓存，固定 Java 9be291b8 实跑：有数值缓存的公式按数值读，没有缓存的为 null）；
 * - 部门编号（Long）只看原始单元格，不经 PHP 浮点：
 *   - 文本（共享字符串、内联字符串、公式的文本缓存）：trim 后照 `new BigDecimal(text).longValue()`，接受 `+`、前导零、
 *     全角等 Unicode 十进制数字、小数（向零截断）与指数写法，超出 long 时取低 64 位（回绕）；
 *   - 数值（含公式的数值缓存）：`<v>` 原文照 `new BigDecimal(v).round(new MathContext(15, HALF_UP)).longValue()`，即
 *     15 位有效数字 HALF_UP 舍入后向零截断，超出 long 时同样回绕；
 *   - 布尔：1、0；错误值与不是数字的文本报错（Java 同样读取失败）。
 *   依据是固定 Java 9be291b8 ExcelUtils.read 对 fixtures/f2e00d9/ 各工作簿的读回（java.json，独立验收实跑）。
 *
 * 用法：php read.php <phpspreadsheet|openspout> <xlsx>；输出 {"library", "version", "rows"} JSON（部门编号为整数）。
 */

require __DIR__ . '/vendor/autoload.php';

const FIELDS = ['登录名称' => 'username', '用户名称' => 'nickname', '部门编号' => 'deptId', '用户邮箱' => 'email',
    '手机号码' => 'mobile', '用户性别' => 'sex', '账号状态' => 'status'];
const DICT = ['sex' => ['男' => 1, '女' => 2], 'status' => ['开启' => 0, '关闭' => 1]];
const MAIN_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
const REL_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';

[$library, $file] = [$argv[1] ?? '', $argv[2] ?? ''];
$sheets = match ($library) {
    'phpspreadsheet' => readWithPhpSpreadsheet($file),
    'openspout' => readWithOpenSpout($file),
    default => throw new InvalidArgumentException('library: phpspreadsheet | openspout'),
};
$raw = rawSheets($file);
if (count($raw) !== count($sheets)) {
    throw new UnexpectedValueException('库读出的工作表数与 XML 不一致');
}
$rows = [];
foreach ($sheets as $index => $sheet) {
    array_push($rows, ...toUserRows($sheet, $raw[$index]));
}
$package = $library === 'phpspreadsheet' ? 'phpoffice/phpspreadsheet' : 'openspout/openspout';
echo json_encode(['library' => $package, 'version' => Composer\InstalledVersions::getPrettyVersion($package), 'rows' => $rows],
    JSON_UNESCAPED_UNICODE | JSON_PRETTY_PRINT | JSON_THROW_ON_ERROR), "\n";

/**
 * @return list<list<array<int, mixed>>> 工作表 → 行（下标 0 是第 1 行）→ 单元格原值（键是从 0 起的列号）
 */
function readWithPhpSpreadsheet(string $file): array
{
    $reader = PhpOffice\PhpSpreadsheet\IOFactory::createReader('Xlsx');
    $reader->setReadDataOnly(true);
    $book = $reader->load($file);
    $sheets = [];
    foreach ($book->getWorksheetIterator() as $sheet) {
        // 从 A1 起的稠密数组，公式不计算（公式单元格是公式文本，下面换成 XML 缓存）
        $sheets[] = $sheet->toArray(null, false, false, false);
    }

    return $sheets;
}

/**
 * @return list<list<array<int, mixed>>>
 */
function readWithOpenSpout(string $file): array
{
    // 保留空行，行下标与行号对应
    $reader = new OpenSpout\Reader\XLSX\Reader(new OpenSpout\Reader\XLSX\Options(SHOULD_PRESERVE_EMPTY_ROWS: true));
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
 * 从工作表 XML 读原始单元格（按 workbook.xml 的工作表顺序）。字符串类单元格（`s`、`inlineStr`）解析成文本（不含
 * `rPh` 注音），其余保留 `<v>` 原文。
 *
 * @return list<array<int, array<int, array{t: string, v: ?string, f: bool}>>> 工作表 → 行下标 → 列下标 → 原始单元格
 */
function rawSheets(string $file): array
{
    $zip = new ZipArchive();
    if ($zip->open($file, ZipArchive::RDONLY) !== true) {
        throw new UnexpectedValueException('不是 xlsx：' . $file);
    }
    try {
        $part = static function (string $name) use ($zip): DOMXPath {
            $xml = $zip->getFromName($name);
            $doc = new DOMDocument();
            if ($xml === false || !$doc->loadXML($xml, LIBXML_NONET)) {
                throw new UnexpectedValueException('缺少或无法解析 ' . $name);
            }
            $xpath = new DOMXPath($doc);
            $xpath->registerNamespace('m', MAIN_NS);
            $xpath->registerNamespace('r', REL_NS);
            $xpath->registerNamespace('p', 'http://schemas.openxmlformats.org/package/2006/relationships');

            return $xpath;
        };
        $targets = [];
        $rels = $part('xl/_rels/workbook.xml.rels');
        foreach (nodes($rels, '/p:Relationships/p:Relationship') as $rel) {
            $target = $rel->getAttribute('Target');
            $targets[$rel->getAttribute('Id')] = str_starts_with($target, '/') ? ltrim($target, '/') : 'xl/' . $target;
        }
        $shared = [];
        if ($zip->locateName('xl/sharedStrings.xml') !== false) {
            $strings = $part('xl/sharedStrings.xml');
            foreach (nodes($strings, '/m:sst/m:si') as $si) {
                $shared[] = richText($strings, $si);
            }
        }
        $sheets = [];
        $book = $part('xl/workbook.xml');
        foreach (nodes($book, '/m:workbook/m:sheets/m:sheet') as $sheet) {
            $id = $sheet->getAttributeNS(REL_NS, 'id');
            $sheets[] = rawCells($part($targets[$id] ?? throw new UnexpectedValueException('找不到工作表 ' . $id)), $shared);
        }

        return $sheets;
    } finally {
        $zip->close();
    }
}

/**
 * @return list<DOMElement>
 */
function nodes(DOMXPath $xpath, string $expression, ?DOMNode $context = null): array
{
    $result = [];
    foreach ($xpath->query($expression, $context) ?: [] as $node) {
        if ($node instanceof DOMElement) {
            $result[] = $node;
        }
    }

    return $result;
}

/**
 * @param list<string> $shared
 * @return array<int, array<int, array{t: string, v: ?string, f: bool}>>
 */
function rawCells(DOMXPath $sheet, array $shared): array
{
    $cells = [];
    $rowIndex = -1;
    foreach (nodes($sheet, '/m:worksheet/m:sheetData/m:row') as $row) {
        $rowIndex = $row->hasAttribute('r') ? (int) $row->getAttribute('r') - 1 : $rowIndex + 1;
        $colIndex = -1;
        foreach (nodes($sheet, 'm:c', $row) as $c) {
            $colIndex = $c->hasAttribute('r') ? columnIndex($c->getAttribute('r')) : $colIndex + 1;
            $type = $c->hasAttribute('t') ? $c->getAttribute('t') : 'n';
            $v = nodes($sheet, 'm:v', $c)[0] ?? null;
            $value = $v?->textContent;
            if ($type === 's' && $value !== null) {
                $value = $shared[(int) $value] ?? throw new UnexpectedValueException('共享字符串下标越界：' . $value);
            } elseif ($type === 'inlineStr') {
                $is = nodes($sheet, 'm:is', $c)[0] ?? null;
                $value = $is === null ? null : richText($sheet, $is);
            }
            $cells[$rowIndex][$colIndex] = ['t' => $type, 'v' => $value, 'f' => nodes($sheet, 'm:f', $c) !== []];
        }
    }

    return $cells;
}

/**
 * 字符串项（`si`、`is`）的文本：直接的 `t`，或各富文本段 `r/t` 相连；不含注音 `rPh`。
 */
function richText(DOMXPath $xpath, DOMElement $node): string
{
    $text = '';
    foreach (nodes($xpath, 'm:t | m:r/m:t', $node) as $t) {
        $text .= $t->textContent;
    }

    return $text;
}

function columnIndex(string $ref): int
{
    preg_match('/^[A-Z]+/', $ref, $m) === 1 || throw new UnexpectedValueException('单元格坐标不合法：' . $ref);
    $index = 0;
    foreach (str_split($m[0]) as $letter) {
        $index = $index * 26 + ord($letter) - 64;
    }

    return $index - 1;
}

/**
 * 单元格的文本：公式单元格用 XML 缓存（没有缓存为空串），其余用库给的值。
 *
 * @param array{t: string, v: ?string, f: bool}|null $raw
 */
function cellText(mixed $value, ?array $raw): string
{
    if ($raw !== null && $raw['f']) {
        return match ($raw['t']) {
            'b' => $raw['v'] === '1' ? 'TRUE' : ($raw['v'] === null ? '' : 'FALSE'),
            default => $raw['v'] ?? '',
        };
    }

    return libraryText($value);
}

function libraryText(mixed $value): string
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
 * 部门编号：只看原始单元格（见文件头）。
 *
 * @param array{t: string, v: ?string, f: bool} $raw
 */
function deptId(array $raw): int
{
    $text = trim((string) $raw['v'], "\x00..\x20");

    return match ($raw['t']) {
        's', 'inlineStr', 'str' => javaLongValue($text, false),
        'b' => $text === '1' ? 1 : 0,
        'e' => throw new UnexpectedValueException('部门编号是错误值：' . $text),
        default => javaLongValue($text, true),
    };
}

/**
 * `new BigDecimal(text)`（数值单元格先 `round(new MathContext(15, HALF_UP))`）再 `longValue()`：向零截断，超出 long 时
 * 取二进制补码的低 64 位。不经 PHP 浮点：十进制数字串按 32 位两段做模 2^64 运算。
 */
function javaLongValue(string $text, bool $round15): int
{
    // BigDecimal 的数字是 Character.isDigit（Unicode 十进制数字，指数部分同样）
    $ascii = preg_replace_callback('/\p{Nd}/u', static fn(array $m): string => (string) unicodeDigit($m[0]), $text);
    if ($ascii === null || preg_match('/^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?\z/', $ascii, $m) !== 1) {
        throw new UnexpectedValueException('部门编号不是数字：' . $text);
    }
    $fraction = ($m[3] ?? '') . ($m[4] ?? '');
    $digits = ltrim(($m[2] ?? '') . $fraction, '0');
    $exponentText = ltrim(ltrim($m[5] ?? '0', '+-'), '0');
    if (strlen($exponentText) > 10) {
        throw new UnexpectedValueException('指数超出 int：' . $text);
    }
    $exponent = (str_starts_with($m[5] ?? '', '-') ? -1 : 1) * (int) $exponentText;
    if ($exponent > 2_147_483_647 || $exponent < -2_147_483_648) {
        throw new UnexpectedValueException('指数超出 int：' . $text);
    }
    $exponent -= strlen($fraction);
    if ($digits === '') {
        return 0;
    }
    if ($round15 && strlen($digits) > 15) {
        $roundUp = $digits[15] >= '5';
        $exponent += strlen($digits) - 15;
        $digits = substr($digits, 0, 15);
        if ($roundUp) {
            $digits = (string) ((int) $digits + 1);
        }
    }
    // 向零截断：整数部分是 digits × 10^exponent
    if ($exponent < 0) {
        $kept = strlen($digits) + $exponent;
        if ($kept <= 0) {
            return 0;
        }
        $digits = substr($digits, 0, $kept);
        $exponent = 0;
    }
    [$hi, $lo] = [0, 0];
    $mul10 = static function (int $digit) use (&$hi, &$lo): void {
        $lo = $lo * 10 + $digit;
        $hi = ($hi * 10 + ($lo >> 32)) & 0xFFFF_FFFF;
        $lo &= 0xFFFF_FFFF;
    };
    foreach (str_split($digits) as $digit) {
        $mul10((int) $digit);
    }
    // 10^64 是 2^64 的倍数，再多的零结果都是 0
    for ($i = 0, $zeros = min($exponent, 64); $i < $zeros; $i++) {
        $mul10(0);
    }
    if ($m[1] === '-') {
        $lo = ((~$lo) & 0xFFFF_FFFF) + 1;
        $hi = (((~$hi) & 0xFFFF_FFFF) + ($lo >> 32)) & 0xFFFF_FFFF;
        $lo &= 0xFFFF_FFFF;
    }

    return ($hi << 32) | $lo;
}

/**
 * Unicode 十进制数字的值（Character.digit）：同一组十个数字连续排列，取它在所在连续段里的位置模 10。
 */
function unicodeDigit(string $char): int
{
    $code = mb_ord($char, 'UTF-8');
    $start = $code;
    while ($start > 0 && preg_match('/^\p{Nd}\z/u', (string) mb_chr($start - 1, 'UTF-8')) === 1) {
        $start--;
    }

    return ($code - $start) % 10;
}

/**
 * @param list<array<int, mixed>> $sheet
 * @param array<int, array<int, array{t: string, v: ?string, f: bool}>> $raw
 * @return list<array<string, int|string|null>>
 */
function toUserRows(array $sheet, array $raw): array
{
    if ($sheet === []) {
        return [];
    }
    $columns = [];
    foreach ($sheet[0] as $index => $title) {
        $title = trim(cellText($title, $raw[0][$index] ?? null));
        if (isset(FIELDS[$title])) {
            $columns[$index] = FIELDS[$title];
        }
    }
    $rows = [];
    foreach (array_slice($sheet, 1, null, true) as $rowIndex => $values) {
        $cells = [];
        foreach ($values as $index => $value) {
            $cells[$index] = trim(cellText($value, $raw[$rowIndex][$index] ?? null));
        }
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
                'deptId' => deptId($raw[$rowIndex][$index] ?? throw new UnexpectedValueException('XML 里没有这个单元格')),
                'sex', 'status' => DICT[$field][$text] ?? null,
                default => $text,
            };
        }
        $rows[] = $row;
    }

    return $rows;
}
