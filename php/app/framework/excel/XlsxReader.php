<?php

declare(strict_types=1);

namespace app\framework\excel;

use app\framework\excel\enums\ValueKind;

/**
 * Excel 导入，对应 Java ExcelUtils#read(file, head)。读取全部工作表（不含图表页），每个工作表第一行为表头，按表头文字（去首尾
 * 空白，同名时取第一列）匹配列，跳过空行；文本按 Java String#trim 去首尾空白（Fesod autoTrim），去完为空按空单元格。任何一个
 * 工作表解析失败都整体报错，调用方在解析成功之后才写库。
 *
 * 只支持 XLSX（zip 包）。压缩包逐条目解压检查（见 ZipReader）；`.xml`、`.rels` 条目按严格 XML 检查（结束标签与嵌套不对即失败，
 * 同 Java SAX）。
 */
final class XlsxReader
{
    private const int MAX_COLUMNS = 16384;

    /**
     * ExcelUtils#read(file, head)：内容为空时返回空列表。
     *
     * @return list<Row>
     */
    public static function read(string $content): array
    {
        if ($content === '') {
            return [];
        }
        if (!str_starts_with($content, 'PK')) {
            throw new ExcelException('只支持 xlsx 格式的 Excel 文件');
        }
        $entries = ZipReader::extract($content, static fn(string $name): bool => str_ends_with($name, '.xml') || str_ends_with($name, '.rels'));
        foreach ($entries as $name => $xml) {
            try {
                self::parse($xml, static function (\XMLReader $reader): void {
                    // 逐个节点读完整份 XML，只校验结构
                    while ($reader->read()) {
                        continue;
                    }
                });
            } catch (ExcelException $e) {
                throw new ExcelException(sprintf('Excel 文件条目 %s 不是合法的 XML: %s', $name, $e->getMessage()), 0, $e);
            }
        }
        $shared = self::readSharedStrings($entries);
        $rows = [];
        foreach (self::worksheetPaths($entries) as [$sheetName, $path]) {
            if (!isset($entries[$path])) {
                throw new ExcelException(sprintf('Excel 工作表「%s」缺少 %s', $sheetName, $path));
            }
            try {
                $sheetRows = self::readSheet($entries[$path], $shared);
            } catch (ExcelException $e) {
                throw new ExcelException(sprintf('Excel 工作表「%s」解析失败: %s', $sheetName, $e->getMessage()), 0, $e);
            }
            array_push($rows, ...self::toRows($sheetRows));
        }

        return $rows;
    }

    /**
     * 在 libxml 内部错误收集下读一份 XML；libxml 的任何错误（标签不匹配、多余内容、非法字符等）都抛 ExcelException。
     *
     * @param \Closure(\XMLReader): void $consume
     */
    private static function parse(string $xml, \Closure $consume): void
    {
        if ($xml === '') {
            throw new ExcelException('XML 内容为空');
        }
        $previous = libxml_use_internal_errors(true);
        libxml_clear_errors();
        try {
            $reader = new \XMLReader();
            if (!$reader->XML($xml, null, LIBXML_NONET | LIBXML_NOERROR | LIBXML_NOWARNING)) {
                throw new ExcelException('XML 无法解析');
            }
            try {
                $consume($reader);
            } finally {
                $reader->close();
            }
            foreach (libxml_get_errors() as $error) {
                if ($error->level >= LIBXML_ERR_ERROR) {
                    throw new ExcelException(sprintf('第 %d 行：%s', $error->line, trim($error->message)));
                }
            }
        } finally {
            libxml_clear_errors();
            libxml_use_internal_errors($previous);
        }
    }

    /**
     * 读到深度为 depth、名为 name（父元素名为 parent）的每个元素就交给 handle。skipSubtree 为 true 时 handle 之后用 next()
     * 越过该元素的子树（handle 已经用 expand() 取走了整棵子树）。
     *
     * @param \Closure(\XMLReader): void $handle
     */
    private static function eachElement(\XMLReader $reader, int $depth, string $name, ?string $parent, bool $skipSubtree, \Closure $handle): void
    {
        $names = [];
        $more = $reader->read();
        while ($more) {
            if ($reader->nodeType === \XMLReader::ELEMENT) {
                $names[$reader->depth] = $reader->localName;
                if ($reader->depth === $depth && $reader->localName === $name && ($parent === null || ($names[$depth - 1] ?? '') === $parent)) {
                    $handle($reader);
                    $more = $skipSubtree ? $reader->next() : $reader->read();
                    continue;
                }
            }
            $more = $reader->read();
        }
    }

    /**
     * 按 workbook.xml 的顺序列出工作表（关系类型为 worksheet，图表页等不读）。
     *
     * @param array<string, string> $entries
     * @return list<array{0: string, 1: string}> 工作表名与条目路径
     */
    private static function worksheetPaths(array $entries): array
    {
        $workbookPath = 'xl/workbook.xml';
        if (isset($entries['_rels/.rels'])) {
            foreach (self::relationships($entries['_rels/.rels']) as $rel) {
                if (str_ends_with($rel['type'], '/officeDocument')) {
                    $workbookPath = ltrim($rel['target'], '/');
                }
            }
        }
        if (!isset($entries[$workbookPath])) {
            throw new ExcelException(sprintf('Excel 文件缺少 %s', $workbookPath));
        }
        /** @var list<array{name: string, ids: list<string>}> $sheets */
        $sheets = [];
        self::parse($entries[$workbookPath], static function (\XMLReader $reader) use (&$sheets): void {
            self::eachElement($reader, 2, 'sheet', 'sheets', false, static function (\XMLReader $reader) use (&$sheets): void {
                $sheet = ['name' => (string) $reader->getAttribute('name'), 'ids' => []];
                while ($reader->moveToNextAttribute()) {
                    if ($reader->localName === 'id') {
                        $sheet['ids'][] = $reader->value;
                    }
                }
                $reader->moveToElement();
                $sheets[] = $sheet;
            });
        });
        $directory = self::dirName($workbookPath);
        $relsPath = ($directory === '' ? '' : $directory . '/') . '_rels/' . basename($workbookPath) . '.rels';
        $targets = [];
        if (isset($entries[$relsPath])) {
            foreach (self::relationships($entries[$relsPath]) as $rel) {
                if (str_ends_with($rel['type'], '/worksheet')) {
                    $targets[$rel['id']] = self::resolvePart($directory, $rel['target']);
                }
            }
        }
        $result = [];
        foreach ($sheets as $sheet) {
            foreach ($sheet['ids'] as $id) {
                if (isset($targets[$id])) {
                    $result[] = [$sheet['name'], $targets[$id]];
                }
            }
        }

        return $result;
    }

    /**
     * @return list<array{id: string, type: string, target: string}>
     */
    private static function relationships(string $xml): array
    {
        $items = [];
        self::parse($xml, static function (\XMLReader $reader) use (&$items): void {
            self::eachElement($reader, 1, 'Relationship', null, false, static function (\XMLReader $reader) use (&$items): void {
                $items[] = [
                    'id' => (string) $reader->getAttribute('Id'),
                    'type' => (string) $reader->getAttribute('Type'),
                    'target' => (string) $reader->getAttribute('Target'),
                ];
            });
        });

        return $items;
    }

    private static function dirName(string $path): string
    {
        $slash = strrpos($path, '/');

        return $slash === false ? '' : substr($path, 0, $slash);
    }

    /**
     * path.Clean(path.Join(dir, target))；以 `/` 开头的目标相对包根。
     */
    private static function resolvePart(string $directory, string $target): string
    {
        $joined = str_starts_with($target, '/') ? $target : $directory . '/' . $target;
        $parts = [];
        foreach (explode('/', $joined) as $part) {
            if ($part === '' || $part === '.') {
                continue;
            }
            if ($part === '..') {
                array_pop($parts);
                continue;
            }
            $parts[] = $part;
        }

        return implode('/', $parts);
    }

    /**
     * @param array<string, string> $entries
     * @return list<string>
     */
    private static function readSharedStrings(array $entries): array
    {
        if (!isset($entries['xl/sharedStrings.xml'])) {
            return [];
        }
        $values = [];
        self::parse($entries['xl/sharedStrings.xml'], static function (\XMLReader $reader) use (&$values): void {
            self::eachElement($reader, 1, 'si', null, true, static function (\XMLReader $reader) use (&$values): void {
                $node = $reader->expand(new \DOMDocument());
                if (!$node instanceof \DOMElement) {
                    throw new ExcelException('共享字符串无法解析');
                }
                $values[] = self::richText($node);
            });
        });

        return $values;
    }

    /**
     * `<si>`、`<is>`：直接的 `<t>` 与各 `<r>` 的 `<t>` 拼接；注音 `<rPh>` 不计入。
     */
    private static function richText(\DOMElement $element): string
    {
        $direct = '';
        $runs = '';
        foreach ($element->childNodes as $child) {
            if (!$child instanceof \DOMElement) {
                continue;
            }
            if ($child->localName === 't') {
                $direct = $child->textContent;
            } elseif ($child->localName === 'r') {
                $run = '';
                foreach ($child->childNodes as $inner) {
                    if ($inner instanceof \DOMElement && $inner->localName === 't') {
                        $run = $inner->textContent;
                    }
                }
                $runs .= $run;
            }
        }

        return self::decodeEscapes($direct . $runs);
    }

    /**
     * 还原 OOXML 的 `_xHHHH_` 转义（POI XSSFRichTextString#utfDecode）；代理对按一个字符还原，孤立的代理项按 U+FFFD。
     */
    public static function decodeEscapes(string $value): string
    {
        if (!str_contains($value, '_x')) {
            return $value;
        }
        $pairs = preg_replace_callback(
            '/_x(D[89AB][0-9A-Fa-f]{2})__x(D[C-F][0-9A-Fa-f]{2})_/',
            static fn(array $m): string => mb_chr(0x10000 + ((((int) hexdec($m[1])) - 0xD800) << 10) + (((int) hexdec($m[2])) - 0xDC00), 'UTF-8') ?: "\u{FFFD}",
            $value,
        ) ?? $value;

        return preg_replace_callback(
            '/_x([0-9A-Fa-f]{4})_/',
            static function (array $m): string {
                $code = (int) hexdec($m[1]);
                if ($code >= 0xD800 && $code <= 0xDFFF) {
                    return "\u{FFFD}";
                }

                return $code === 0 ? "\0" : (mb_chr($code, 'UTF-8') ?: '');
            },
            $pairs,
        ) ?? $pairs;
    }

    /**
     * 读出各行的单元格（按列下标放置），行按出现顺序。
     *
     * @param list<string> $shared
     * @return list<list<CellValue>>
     */
    private static function readSheet(string $xml, array $shared): array
    {
        $rows = [];
        self::parse($xml, static function (\XMLReader $reader) use (&$rows, $shared): void {
            self::eachElement($reader, 2, 'row', 'sheetData', true, static function (\XMLReader $reader) use (&$rows, $shared): void {
                $node = $reader->expand(new \DOMDocument());
                if (!$node instanceof \DOMElement) {
                    throw new ExcelException('行无法解析');
                }
                $rows[] = self::readRow($node, $shared);
            });
        });

        return $rows;
    }

    /**
     * @param list<string> $shared
     * @return list<CellValue>
     */
    private static function readRow(\DOMElement $row, array $shared): array
    {
        $cells = [];
        $next = 0;
        foreach ($row->childNodes as $child) {
            if (!$child instanceof \DOMElement || $child->localName !== 'c') {
                continue;
            }
            $column = $next;
            $ref = $child->getAttribute('r');
            if ($ref !== '') {
                $column = self::columnIndex($ref) ?? throw new ExcelException(sprintf('单元格引用 "%s" 不合法', $ref));
            }
            $next = $column + 1;
            $value = self::autoTrim(self::cellOf($child, $shared));
            for ($i = count($cells); $i < $column; $i++) {
                $cells[$i] = new CellValue();
            }
            $cells[$column] = $value;
        }

        return array_values($cells);
    }

    /**
     * @param list<string> $shared
     */
    private static function cellOf(\DOMElement $cell, array $shared): CellValue
    {
        $value = null;
        $inline = '';
        foreach ($cell->childNodes as $child) {
            if (!$child instanceof \DOMElement) {
                continue;
            }
            if ($child->localName === 'v') {
                $value = $child->textContent;
            } elseif ($child->localName === 'is') {
                $inline = self::richText($child);
            }
        }
        $type = $cell->getAttribute('t');

        return match ($type) {
            's' => $value === null ? new CellValue() : new CellValue(
                ValueKind::STRING,
                $shared[self::sharedIndex($value, count($shared))],
            ),
            'inlineStr' => new CellValue(ValueKind::STRING, $inline),
            'str', 'd' => $value === null ? new CellValue() : new CellValue(ValueKind::STRING, self::decodeEscapes($value)),
            'b' => $value === null ? new CellValue() : new CellValue(ValueKind::BOOL, trim($value) === '1' ? 'true' : 'false'),
            // 错误值（#N/A 等）按空单元格
            'e' => new CellValue(),
            '', 'n' => self::numberOf($value),
            default => throw new ExcelException(sprintf('单元格类型 "%s" 不支持', $type)),
        };
    }

    private static function numberOf(?string $value): CellValue
    {
        if ($value === null || trim($value) === '') {
            return new CellValue();
        }
        $raw = trim($value);
        if (!JavaNumbers::isDecimal($raw)) {
            throw new ExcelException(sprintf('数值 "%s" 不合法', $raw));
        }

        return new CellValue(ValueKind::NUMBER, $raw);
    }

    private static function sharedIndex(string $value, int $count): int
    {
        $index = JavaNumbers::parseInt(trim($value));
        if ($index === null || $index < 0 || $index >= $count) {
            throw new ExcelException(sprintf('共享字符串编号 "%s" 不存在', $value));
        }

        return $index;
    }

    /**
     * 单元格引用（如 AB12）的列下标，从 0 开始。
     */
    public static function columnIndex(string $ref): ?int
    {
        if (preg_match('/^[A-Za-z]+/', $ref, $m) !== 1) {
            return null;
        }
        $index = 0;
        foreach (str_split(strtoupper($m[0])) as $letter) {
            $index = $index * 26 + (ord($letter) - ord('A') + 1);
            if ($index > self::MAX_COLUMNS) {
                return null;
            }
        }

        return $index - 1;
    }

    /**
     * Java String#trim 去掉首尾不大于空格的字符，去完为空按空单元格（ReadCellData#checkEmpty）。
     */
    private static function autoTrim(CellValue $cell): CellValue
    {
        if ($cell->kind !== ValueKind::STRING) {
            return $cell;
        }
        $trimmed = trim($cell->text, "\x00..\x20");

        return $trimmed === '' ? new CellValue() : new CellValue(ValueKind::STRING, $trimmed);
    }

    /**
     * 第一行为表头，其余非空行为数据。
     *
     * @param list<list<CellValue>> $sheetRows
     * @return list<Row>
     */
    private static function toRows(array $sheetRows): array
    {
        if ($sheetRows === []) {
            return [];
        }
        $columns = [];
        foreach ($sheetRows[0] as $index => $cell) {
            $name = match ($cell->kind) {
                ValueKind::STRING, ValueKind::BOOL => $cell->text,
                ValueKind::NUMBER => JavaNumbers::plainString($cell->text),
                ValueKind::EMPTY => '',
            };
            if ($name === '' || isset($columns[$name])) {
                continue;
            }
            $columns[$name] = $index;
        }
        $rows = [];
        foreach (array_slice($sheetRows, 1) as $cells) {
            if (self::isBlank($cells)) {
                continue;
            }
            $rows[] = new Row($columns, $cells);
        }

        return $rows;
    }

    /**
     * @param list<CellValue> $cells
     */
    private static function isBlank(array $cells): bool
    {
        foreach ($cells as $cell) {
            if ($cell->kind !== ValueKind::EMPTY) {
                return false;
            }
        }

        return true;
    }
}
