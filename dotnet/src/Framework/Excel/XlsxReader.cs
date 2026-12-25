using System.Globalization;
using System.Text;
using System.Xml;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web.Multipart;

namespace Yudao.Framework.Excel;

/// <summary>
/// 读取导入的 xlsx、CSV，对应 Java <c>ExcelUtils#read(file, head)</c>（Fesod <c>doReadAllSync</c>），规则同家族已验收的 Rust、Go：
/// <list type="bullet">
/// <item>读<b>全部工作表</b>（按 workbook 顺序，关系类型不是 worksheet 的图表页不读），每张表第一行是表头，各表的数据行顺序拼接；
/// 按表头文字匹配列（<see cref="ExcelRow"/>）。</item>
/// <item>文本单元格先按 <c>String#trim</c> 去首尾空白（只去不大于 U+0020 的字符），去完为空等同空单元格；全空行跳过。</item>
/// <item>共享字符串（含富文本，忽略注音）、<c>inlineStr</c>、<c>str</c>、<c>d</c>、布尔、错误值（按原文）、数值（原文保留）；其它 <c>t</c> 值报错。
/// 单元格没有 <c>r</c> 时列号顺序递增，列号上限 16384。</item>
/// <item>先过 <see cref="ZipGuard"/>（条目数、实际解压总量、压缩比、zip64、加密），再对<b>每个</b> <c>.xml</c> 与 <c>.rels</c> 条目严格解析到结尾
/// （DTD 禁止、不解析外部实体），任何一个不良构、任何一张工作表解析失败都整体失败，调用方在读完全部工作表之后才写库。</item>
/// <item>同 Fesod <c>ExcelTypeEnum#recognitionExcelType</c> 按文件头识别 xlsx、xls，其它内容都当 CSV 读（<see cref="CsvParser"/>）；
/// 内容为空返回空列表，xls 不支持，报 <see cref="ExcelException"/>。</item>
/// </list>
/// </summary>
public static class XlsxReader
{
    private const string UnsupportedFormat = "不支持 xls 格式的 Excel 文件，请使用 xlsx 或 CSV";

    private static ReadOnlySpan<byte> XlsxMagic => "PK\u0003\u0004"u8;

    private static ReadOnlySpan<byte> XlsMagic => [0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1];

    private static ReadOnlySpan<byte> Utf8Bom => [0xEF, 0xBB, 0xBF];

    private static readonly XmlReaderSettings Settings = new()
    {
        DtdProcessing = DtdProcessing.Prohibit,
        XmlResolver = null,
        CloseInput = false,
        IgnoreWhitespace = false,
        IgnoreComments = true,
        IgnoreProcessingInstructions = true,
    };

    /// <summary>读取整个文件的字节。</summary>
    public static IReadOnlyList<ExcelRow> Read(byte[] content, ExcelReadOptions? options = null)
    {
        ArgumentNullException.ThrowIfNull(content);
        using var stream = new MemoryStream(content, writable: false);
        return Read(stream, options);
    }

    /// <summary>读取可 seek 的流（例如 <c>MultipartFile.OpenRead()</c>），不关闭流。</summary>
    public static IReadOnlyList<ExcelRow> Read(Stream stream, ExcelReadOptions? options = null) =>
        Read(stream, ZipLimits.Default, options ?? ExcelReadOptions.Default);

    internal static IReadOnlyList<ExcelRow> Read(Stream stream, ZipLimits zipLimits, ExcelReadOptions options)
    {
        ArgumentNullException.ThrowIfNull(stream);
        if (!stream.CanSeek)
        {
            throw new ArgumentException("需要可 seek 的流", nameof(stream));
        }
        if (stream.Length == 0)
        {
            return [];
        }
        stream.Position = 0;
        Span<byte> buffer = stackalloc byte[8];
        ReadOnlySpan<byte> head = buffer[..stream.ReadAtLeast(buffer, buffer.Length, throwOnEndOfStream: false)];
        if (head.StartsWith(XlsMagic))
        {
            throw new ExcelException(UnsupportedFormat);
        }
        if (!head.StartsWith(XlsxMagic))
        {
            return ReadCsv(stream, options);
        }
        try
        {
            return ReadWorkbook(stream, zipLimits, options);
        }
        catch (InvalidOperationException exception) when (exception is not ExcelException)
        {
            // XmlReader 的用法错误（例如元素里嵌套了子元素时读文本）：文件内容不合法
            throw new ExcelException("Excel 文件不是合法的 xlsx: " + exception.Message, exception);
        }
    }

    /// <summary>
    /// 只有一张表，第一条记录为表头。按 UTF-8 解码（Java 取 JVM 默认字符集），跳过开头的 BOM。单元格都是文本：全是空白时为空单元格，
    /// 否则按 <c>String#trim</c> 去首尾空白，只剩控制字符时得到空串。与工作表不同，全是空单元格的行（如 <c>,,</c>）也算一行数据。
    /// </summary>
    private static List<ExcelRow> ReadCsv(Stream stream, ExcelReadOptions options)
    {
        var content = new byte[stream.Length];
        stream.Position = 0;
        stream.ReadExactly(content);
        var data = content.AsSpan();
        var text = JavaCharsets.DecodeUtf8(data.StartsWith(Utf8Bom) ? data[Utf8Bom.Length..] : data);
        var budget = new CellBudget(options.MaxCells);
        var records = new List<ExcelCellValue[]>();
        foreach (var record in CsvParser.Read(text))
        {
            budget.Reserve(record.Count);
            records.Add([.. record.Select(value =>
                StringUtils.HasText(value) ? new ExcelCellValue(ExcelCellValueKind.String, StringUtils.Trim(value)) : default)]);
        }
        var rows = new List<ExcelRow>();
        AppendRows(rows, records, keepBlankRows: true);
        return rows;
    }

    private static List<ExcelRow> ReadWorkbook(Stream stream, ZipLimits zipLimits, ExcelReadOptions options)
    {
        var parts = ZipGuard.ReadXmlParts(stream, zipLimits);
        foreach (var (name, data) in parts)
        {
            try
            {
                CheckWellFormed(data);
            }
            catch (XmlException exception)
            {
                throw new ExcelException($"Excel 文件条目 {name} 不是合法的 XML: {exception.Message}", exception);
            }
        }
        var shared = ReadSharedStrings(parts);
        var sheets = WorksheetPaths(parts);
        var rows = new List<ExcelRow>();
        var budget = new CellBudget(options.MaxCells);
        foreach (var sheet in sheets)
        {
            if (!parts.TryGetValue(sheet.Path, out var data))
            {
                throw new ExcelException($"Excel 工作表「{sheet.Name}」缺少 {sheet.Path}");
            }
            List<ExcelCellValue[]> sheetRows;
            try
            {
                sheetRows = ReadSheet(data, shared, options, budget);
            }
            catch (XmlException exception)
            {
                throw new ExcelException($"Excel 工作表「{sheet.Name}」解析失败: {exception.Message}", exception);
            }
            catch (ExcelException exception)
            {
                throw new ExcelException($"Excel 工作表「{sheet.Name}」解析失败: {exception.Message}", exception);
            }
            AppendRows(rows, sheetRows, keepBlankRows: false);
        }
        return rows;
    }

    private static XmlReader CreateReader(byte[] data) =>
        XmlReader.Create(new MemoryStream(data, writable: false), Settings);

    private static void CheckWellFormed(byte[] data)
    {
        using var reader = CreateReader(data);
        while (reader.Read())
        {
            // 一直读到结尾：结束标签与嵌套不对即抛 XmlException
        }
    }

    // ---- 子元素遍历：Enter 进入当前元素，NextChildElement 定位到下一个子元素（子元素必须被完整消费），Leave 越过结束标签 ----

    private static (int Depth, bool Empty) Enter(XmlReader reader)
    {
        var scope = (reader.Depth, reader.IsEmptyElement);
        reader.Read();
        return scope;
    }

    private static bool NextChildElement(XmlReader reader, int parentDepth)
    {
        while (reader.Depth > parentDepth)
        {
            if (reader.NodeType == XmlNodeType.Element)
            {
                return true;
            }
            reader.Read();
        }
        return false;
    }

    private static void Leave(XmlReader reader, bool empty)
    {
        if (!empty)
        {
            reader.Read();
        }
    }

    // ---- 关系与工作表路径 ----

    private sealed record Relationship(string Id, string Type, string Target);

    private sealed record SheetRef(string Name, string Path);

    private static List<Relationship> ReadRelationships(byte[] data)
    {
        var result = new List<Relationship>();
        using var reader = CreateReader(data);
        while (reader.Read())
        {
            if (reader.NodeType == XmlNodeType.Element && reader.Depth == 1 && reader.LocalName == "Relationship")
            {
                result.Add(new Relationship(
                    reader.GetAttribute("Id") ?? "", reader.GetAttribute("Type") ?? "", reader.GetAttribute("Target") ?? ""));
            }
        }
        return result;
    }

    /// <summary>按 workbook.xml 的顺序列出工作表（关系类型为 worksheet，图表页等不读）。</summary>
    private static List<SheetRef> WorksheetPaths(Dictionary<string, byte[]> parts)
    {
        var workbookPath = "xl/workbook.xml";
        if (parts.TryGetValue("_rels/.rels", out var rootRels))
        {
            foreach (var relationship in ReadRelationships(rootRels))
            {
                if (relationship.Type.EndsWith("/officeDocument", StringComparison.Ordinal))
                {
                    workbookPath = relationship.Target.StartsWith('/') ? relationship.Target[1..] : relationship.Target;
                }
            }
        }
        if (!parts.TryGetValue(workbookPath, out var workbook))
        {
            throw new ExcelException($"Excel 文件缺少 {workbookPath}");
        }

        var declared = new List<(string Name, List<string> Ids)>();
        using (var reader = CreateReader(workbook))
        {
            string? parent = null;
            while (reader.Read())
            {
                if (reader.NodeType != XmlNodeType.Element)
                {
                    continue;
                }
                if (reader.Depth == 1)
                {
                    parent = reader.LocalName;
                }
                else if (reader.Depth == 2 && parent == "sheets" && reader.LocalName == "sheet")
                {
                    var ids = new List<string>();
                    var name = reader.GetAttribute("name") ?? "";
                    if (reader.MoveToFirstAttribute())
                    {
                        do
                        {
                            if (reader.LocalName == "id")
                            {
                                ids.Add(reader.Value);
                            }
                        }
                        while (reader.MoveToNextAttribute());
                        reader.MoveToElement();
                    }
                    declared.Add((name, ids));
                }
            }
        }

        var slash = workbookPath.LastIndexOf('/');
        var dir = slash < 0 ? "" : workbookPath[..slash];
        var baseName = slash < 0 ? workbookPath : workbookPath[(slash + 1)..];
        var relsPath = (dir.Length == 0 ? "" : dir + "/") + "_rels/" + baseName + ".rels";
        var targets = new Dictionary<string, string>(StringComparer.Ordinal);
        if (parts.TryGetValue(relsPath, out var rels))
        {
            foreach (var relationship in ReadRelationships(rels))
            {
                if (relationship.Type.EndsWith("/worksheet", StringComparison.Ordinal))
                {
                    targets[relationship.Id] = ResolvePart(dir, relationship.Target);
                }
            }
        }
        var sheets = new List<SheetRef>();
        foreach (var (name, ids) in declared)
        {
            foreach (var id in ids)
            {
                if (targets.TryGetValue(id, out var target))
                {
                    sheets.Add(new SheetRef(name, target));
                    break;
                }
            }
        }
        return sheets;
    }

    private static string ResolvePart(string dir, string target)
    {
        if (target.StartsWith('/'))
        {
            return target[1..];
        }
        var segments = new List<string>();
        foreach (var segment in (dir.Length == 0 ? target : dir + "/" + target).Split('/'))
        {
            if (segment.Length == 0 || segment == ".")
            {
                continue;
            }
            if (segment == ".." && segments.Count > 0 && segments[^1] != "..")
            {
                segments.RemoveAt(segments.Count - 1);
            }
            else
            {
                segments.Add(segment);
            }
        }
        return string.Join('/', segments);
    }

    // ---- 共享字符串与富文本 ----

    private static List<string> ReadSharedStrings(Dictionary<string, byte[]> parts)
    {
        var values = new List<string>();
        if (!parts.TryGetValue("xl/sharedStrings.xml", out var data))
        {
            return values;
        }
        using var reader = CreateReader(data);
        reader.MoveToContent();
        if (reader.NodeType != XmlNodeType.Element)
        {
            return values;
        }
        var (depth, empty) = Enter(reader);
        while (NextChildElement(reader, depth))
        {
            if (reader.LocalName == "si")
            {
                values.Add(ReadRichText(reader));
            }
            else
            {
                reader.Skip();
            }
        }
        Leave(reader, empty);
        return values;
    }

    /// <summary>
    /// <c>&lt;si&gt;</c> 与 <c>&lt;is&gt;</c>：直接的 <c>&lt;t&gt;</c> 或各 <c>&lt;r&gt;</c> 的 <c>&lt;t&gt;</c> 拼接，注音 <c>&lt;rPh&gt;</c> 不计入，
    /// 最后还原 <c>_xHHHH_</c>。
    /// </summary>
    private static string ReadRichText(XmlReader reader)
    {
        string? direct = null;
        StringBuilder? runs = null;
        var (depth, empty) = Enter(reader);
        while (NextChildElement(reader, depth))
        {
            switch (reader.LocalName)
            {
                case "t":
                    direct = reader.ReadElementContentAsString();
                    break;
                case "r":
                    runs ??= new StringBuilder();
                    runs.Append(ReadRunText(reader));
                    break;
                default:
                    reader.Skip();
                    break;
            }
        }
        Leave(reader, empty);
        return XlsxEscapes.Decode(runs is null ? direct ?? "" : (direct ?? "") + runs);
    }

    private static string ReadRunText(XmlReader reader)
    {
        var text = "";
        var (depth, empty) = Enter(reader);
        while (NextChildElement(reader, depth))
        {
            if (reader.LocalName == "t")
            {
                text = reader.ReadElementContentAsString();
            }
            else
            {
                reader.Skip();
            }
        }
        Leave(reader, empty);
        return text;
    }

    // ---- 工作表 ----

    private sealed class CellBudget(int max)
    {
        private int _used;

        public void Reserve(int count)
        {
            _used += count;
            if (_used > max)
            {
                throw new ExcelException($"Excel 文件的单元格总数超过 {max}");
            }
        }
    }

    /// <summary>读出各行的单元格（按列下标放置），行按出现顺序；不看行的 <c>r</c> 属性。</summary>
    private static List<ExcelCellValue[]> ReadSheet(byte[] data, List<string> shared, ExcelReadOptions options, CellBudget budget)
    {
        var rows = new List<ExcelCellValue[]>();
        using var reader = CreateReader(data);
        reader.MoveToContent();
        if (reader.NodeType != XmlNodeType.Element)
        {
            return rows;
        }
        var (depth, empty) = Enter(reader);
        while (NextChildElement(reader, depth))
        {
            if (reader.LocalName == "sheetData")
            {
                ReadSheetData(reader, shared, options, budget, rows);
            }
            else
            {
                reader.Skip();
            }
        }
        Leave(reader, empty);
        return rows;
    }

    private static void ReadSheetData(
        XmlReader reader, List<string> shared, ExcelReadOptions options, CellBudget budget, List<ExcelCellValue[]> rows)
    {
        var (depth, empty) = Enter(reader);
        while (NextChildElement(reader, depth))
        {
            if (reader.LocalName == "row")
            {
                if (rows.Count >= options.MaxRows)
                {
                    throw new ExcelException($"Excel 工作表的行数超过 {options.MaxRows}");
                }
                rows.Add(ReadRow(reader, shared, budget));
            }
            else
            {
                reader.Skip();
            }
        }
        Leave(reader, empty);
    }

    private static ExcelCellValue[] ReadRow(XmlReader reader, List<string> shared, CellBudget budget)
    {
        var cells = new List<ExcelCellValue>();
        var next = 0;
        var (depth, empty) = Enter(reader);
        while (NextChildElement(reader, depth))
        {
            if (reader.LocalName != "c")
            {
                reader.Skip();
                continue;
            }
            var cellRef = reader.GetAttribute("r") ?? "";
            var type = reader.GetAttribute("t") ?? "";
            string? value = null;
            string? inline = null;
            var (cellDepth, cellEmpty) = Enter(reader);
            while (NextChildElement(reader, cellDepth))
            {
                switch (reader.LocalName)
                {
                    case "v":
                        value = reader.ReadElementContentAsString();
                        break;
                    case "is":
                        inline = ReadRichText(reader);
                        break;
                    default:
                        reader.Skip();
                        break;
                }
            }
            Leave(reader, cellEmpty);

            var column = next;
            if (cellRef.Length > 0)
            {
                if (!TryColumnIndex(cellRef, out column))
                {
                    throw new ExcelException($"单元格引用 {cellRef} 不合法");
                }
            }
            next = column + 1;
            var cell = AutoTrim(CellOf(type, value, inline, shared));
            if (cells.Count <= column)
            {
                budget.Reserve(column + 1 - cells.Count);
                while (cells.Count <= column)
                {
                    cells.Add(default);
                }
            }
            cells[column] = cell;
        }
        Leave(reader, empty);
        return [.. cells];
    }

    private static ExcelCellValue CellOf(string type, string? value, string? inline, List<string> shared)
    {
        switch (type)
        {
            case "s":
                if (value is null)
                {
                    return default;
                }
                if (!int.TryParse(value.Trim(), NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var index)
                    || index < 0 || index >= shared.Count)
                {
                    throw new ExcelException($"共享字符串编号 {value} 不存在");
                }
                return new ExcelCellValue(ExcelCellValueKind.String, shared[index]);
            case "inlineStr":
                return new ExcelCellValue(ExcelCellValueKind.String, inline ?? "");
            case "str" or "d" or "e":
                return value is null ? default : new ExcelCellValue(ExcelCellValueKind.String, XlsxEscapes.Decode(value));
            case "b":
                return value is null
                    ? default
                    : new ExcelCellValue(ExcelCellValueKind.Bool, value.Trim() == "1" ? "true" : "false");
            case "" or "n":
                var raw = value?.Trim() ?? "";
                if (raw.Length == 0)
                {
                    return default;
                }
                if (!ExcelNumber.IsValid(raw))
                {
                    throw new ExcelException($"数值 {raw} 不合法");
                }
                return new ExcelCellValue(ExcelCellValueKind.Number, raw);
            default:
                throw new ExcelException($"单元格类型 {type} 不支持");
        }
    }

    /// <summary>单元格引用（如 AB12）的列下标，从 0 开始；列号超过 16384 或没有列字母为不合法。</summary>
    internal static bool TryColumnIndex(string cellRef, out int column)
    {
        var index = 0;
        var letters = 0;
        column = 0;
        foreach (var c in cellRef)
        {
            if (!char.IsAsciiLetter(c))
            {
                break;
            }
            index = (index * 26) + (c | 0x20) - 'a' + 1;
            letters++;
            if (index > 16384)
            {
                return false;
            }
        }
        if (letters == 0)
        {
            return false;
        }
        column = index - 1;
        return true;
    }

    /// <summary>Java <c>String#trim</c>，去完为空按空单元格（<c>ReadCellData#checkEmpty</c>）。</summary>
    private static ExcelCellValue AutoTrim(ExcelCellValue cell)
    {
        if (cell.Kind != ExcelCellValueKind.String)
        {
            return cell;
        }
        var trimmed = StringUtils.Trim(cell.Text!);
        return trimmed.Length == 0 ? default : new ExcelCellValue(ExcelCellValueKind.String, trimmed);
    }

    // ---- 行 ----

    /// <summary>第一行为表头，其余为数据；全空行只在 <paramref name="keepBlankRows"/> 时保留。</summary>
    private static void AppendRows(List<ExcelRow> rows, List<ExcelCellValue[]> sheetRows, bool keepBlankRows)
    {
        if (sheetRows.Count == 0)
        {
            return;
        }
        var columns = new Dictionary<string, int>(StringComparer.Ordinal);
        var header = sheetRows[0];
        for (var index = 0; index < header.Length; index++)
        {
            var cell = header[index];
            var name = cell.Kind switch
            {
                ExcelCellValueKind.String or ExcelCellValueKind.Bool => cell.Text,
                ExcelCellValueKind.Number => ExcelNumber.ToPlainString(cell.Text!),
                _ => null,
            };
            if (!string.IsNullOrEmpty(name))
            {
                columns.TryAdd(name, index);
            }
        }
        for (var i = 1; i < sheetRows.Count; i++)
        {
            var cells = sheetRows[i];
            if (keepBlankRows || cells.Any(cell => cell.Kind != ExcelCellValueKind.Empty))
            {
                rows.Add(new ExcelRow(columns, cells));
            }
        }
    }
}
