using System.Globalization;
using System.IO.Compression;
using System.Text;

namespace Yudao.Framework.Excel;

/// <summary>
/// 把表头与数据写成 xlsx 的字节，对应 Java <c>ExcelUtils#write</c>（Fesod + POI）。只用 System.IO.Compression，手写最小 OOXML：
/// <list type="bullet">
/// <item>一个工作表、一行表头；文件是 xlsx（下载的文件名沿用 Java 的 <c>.xls</c>）。</item>
/// <item>表头样式同 Fesod DefaultStyle：宋体 14 号加粗、25% 灰（索引色 22）实心填充、细边框、水平垂直居中、自动换行；内容单元格没有样式，日期用 <c>yyyy\-mm\-dd\ hh:mm:ss</c>。</item>
/// <item>列宽同 <c>ColumnWidthMatchStyleStrategy</c>：表头与各单元格宽度文字的 UTF-8 字节数加 2 取最大，上限 255，写成 <c>&lt;col width&gt;</c> 的整数。</item>
/// <item>字符串走共享字符串，空单元格不写；单元格文本超过 32767 个 UTF-16 码元时报错（POI 同样抛异常）。</item>
/// </list>
/// 整个文件在内存里生成，失败时抛 <see cref="ExcelException"/>，调用方在写响应头之前就能得到异常。
/// </summary>
public static class XlsxWriter
{
    /// <summary><c>ColumnWidthMatchStyleStrategy.MAX_COLUMN_WIDTH</c>。</summary>
    public const int MaxColumnWidth = 255;

    /// <summary>POI <c>SpreadsheetVersion.EXCEL2007#getMaxTextLength</c>：超过时 POI 抛 IllegalArgumentException。</summary>
    public const int MaxCellLength = 32767;

    private const int MaxColumns = 16384;
    private const int MaxRows = 1_048_576;

    // 固定的修改时间，同样的内容得到同样的字节
    private static readonly DateTimeOffset EntryTime = new(1980, 1, 1, 0, 0, 0, TimeSpan.Zero);

    private static readonly UTF8Encoding Utf8 = new(false);

    /// <summary>
    /// 生成 xlsx。<paramref name="rows"/> 每行的单元格数必须等于表头数。
    /// </summary>
    /// <exception cref="ExcelException">单元格文本超过 32767 个字符，或行数超过工作表的上限。</exception>
    public static byte[] Write(
        string sheetName,
        IReadOnlyList<string> headers,
        IReadOnlyList<IReadOnlyList<ExcelCell>> rows,
        ExcelWriteStyle style = ExcelWriteStyle.SharedStrings)
    {
        ArgumentNullException.ThrowIfNull(sheetName);
        ArgumentNullException.ThrowIfNull(headers);
        ArgumentNullException.ThrowIfNull(rows);
        if (style != ExcelWriteStyle.SharedStrings)
        {
            throw new ArgumentOutOfRangeException(nameof(style), style, "只实现了共享字符串风格");
        }
        if (headers.Count > MaxColumns)
        {
            throw new ArgumentException($"Excel 最多 {MaxColumns} 列，表头有 {headers.Count} 列", nameof(headers));
        }
        if (rows.Count + 1L > MaxRows)
        {
            throw new ExcelException($"Excel 工作表最多 {MaxRows} 行，实际有 {rows.Count + 1L} 行");
        }
        for (var i = 0; i < rows.Count; i++)
        {
            if (rows[i].Count != headers.Count)
            {
                throw new ArgumentException($"Excel 第 {i + 2} 行有 {rows[i].Count} 列，表头有 {headers.Count} 列", nameof(rows));
            }
        }

        var shared = new SharedStrings();
        var sheetXml = BuildSheet(headers, rows, shared);
        using var buffer = new MemoryStream();
        using (var archive = new ZipArchive(buffer, ZipArchiveMode.Create, leaveOpen: true))
        {
            AddEntry(archive, "[Content_Types].xml", XlsxParts.ContentTypes);
            AddEntry(archive, "_rels/.rels", XlsxParts.RootRels);
            AddEntry(archive, "xl/workbook.xml", BuildWorkbook(sheetName));
            AddEntry(archive, "xl/_rels/workbook.xml.rels", XlsxParts.WorkbookRels);
            AddEntry(archive, "xl/styles.xml", XlsxParts.Styles);
            AddEntry(archive, "xl/sharedStrings.xml", shared.ToXml());
            AddEntry(archive, "xl/worksheets/sheet1.xml", sheetXml);
        }
        return buffer.ToArray();
    }

    /// <summary>列下标（从 0 开始）转列名：0 为 A，26 为 AA。</summary>
    internal static string ColumnName(int index)
    {
        var name = "";
        while (index >= 0)
        {
            name = (char)('A' + (index % 26)) + name;
            index = (index / 26) - 1;
        }
        return name;
    }

    private static void AddEntry(ZipArchive archive, string name, string content)
    {
        var entry = archive.CreateEntry(name, CompressionLevel.Optimal);
        entry.LastWriteTime = EntryTime;
        using var stream = entry.Open();
        stream.Write(Utf8.GetBytes(content));
    }

    private static string BuildWorkbook(string sheetName)
    {
        var text = new StringBuilder(XlsxParts.XmlHeader);
        text.Append("<workbook xmlns=\"").Append(XlsxParts.MainNamespace)
            .Append("\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">")
            .Append("<sheets><sheet name=\"");
        AppendEscapedAttribute(text, sheetName);
        text.Append("\" sheetId=\"1\" r:id=\"rId1\"/></sheets></workbook>");
        return text.ToString();
    }

    private static string BuildSheet(
        IReadOnlyList<string> headers, IReadOnlyList<IReadOnlyList<ExcelCell>> rows, SharedStrings shared)
    {
        var columnNames = new string[headers.Count];
        for (var i = 0; i < columnNames.Length; i++)
        {
            columnNames[i] = ColumnName(i);
        }
        var widths = new int[headers.Count];
        var data = new StringBuilder();

        data.Append("<row r=\"1\">");
        for (var col = 0; col < headers.Count; col++)
        {
            AppendCell(data, columnNames[col], 1, ExcelCell.OfText(headers[col]), true, widths, col, shared);
        }
        data.Append("</row>");
        for (var i = 0; i < rows.Count; i++)
        {
            var row = rows[i];
            var rowNumber = i + 2;
            data.Append(CultureInfo.InvariantCulture, $"<row r=\"{rowNumber}\">");
            for (var col = 0; col < row.Count; col++)
            {
                AppendCell(data, columnNames[col], rowNumber, row[col], false, widths, col, shared);
            }
            data.Append("</row>");
        }

        var sheet = new StringBuilder(XlsxParts.XmlHeader, data.Length + 512);
        sheet.Append("<worksheet xmlns=\"").Append(XlsxParts.MainNamespace).Append("\">");
        if (headers.Count > 0)
        {
            sheet.Append(CultureInfo.InvariantCulture, $"<dimension ref=\"A1:{columnNames[^1]}{rows.Count + 1}\"/>");
        }
        sheet.Append("<sheetViews><sheetView workbookViewId=\"0\"/></sheetViews><sheetFormatPr defaultRowHeight=\"15\"/>");
        if (widths.Length > 0)
        {
            sheet.Append("<cols>");
            for (var col = 0; col < widths.Length; col++)
            {
                sheet.Append(CultureInfo.InvariantCulture,
                    $"<col min=\"{col + 1}\" max=\"{col + 1}\" width=\"{widths[col]}\" customWidth=\"1\"/>");
            }
            sheet.Append("</cols>");
        }
        sheet.Append("<sheetData>").Append(data).Append("</sheetData></worksheet>");
        return sheet.ToString();
    }

    private static void AppendCell(
        StringBuilder data, string columnName, int rowNumber, ExcelCell cell, bool header, int[] widths, int col, SharedStrings shared)
    {
        if (cell.TryGetWidth(out var size))
        {
            widths[col] = Math.Max(widths[col], Math.Min(size + 2, MaxColumnWidth));
        }
        switch (cell.Kind)
        {
            case ExcelCellKind.Text:
                var text = cell.TextValue!;
                if (text.Length > MaxCellLength)
                {
                    throw new ExcelException($"Excel 单元格 {columnName}{rowNumber} 的文本超过 {MaxCellLength} 个字符");
                }
                data.Append(CultureInfo.InvariantCulture, $"<c r=\"{columnName}{rowNumber}\"");
                if (header)
                {
                    data.Append(CultureInfo.InvariantCulture, $" s=\"{XlsxParts.StyleHeader}\"");
                }
                data.Append(CultureInfo.InvariantCulture, $" t=\"s\"><v>{shared.Index(text)}</v></c>");
                break;
            case ExcelCellKind.Number:
                data.Append(CultureInfo.InvariantCulture, $"<c r=\"{columnName}{rowNumber}\"><v>{cell.IntegerValue}</v></c>");
                break;
            case ExcelCellKind.DecimalNumber:
                data.Append(CultureInfo.InvariantCulture, $"<c r=\"{columnName}{rowNumber}\"><v>{cell.TextValue}</v></c>");
                break;
            case ExcelCellKind.Boolean:
                data.Append(CultureInfo.InvariantCulture, $"<c r=\"{columnName}{rowNumber}\" t=\"b\"><v>{cell.IntegerValue}</v></c>");
                break;
            case ExcelCellKind.DateTime:
                data.Append(CultureInfo.InvariantCulture,
                    $"<c r=\"{columnName}{rowNumber}\" s=\"{XlsxParts.StyleDateTime}\"><v>{JavaDateTimeText.ToExcelSerialText(cell.DateTimeValue)}</v></c>");
                break;
            default:
                // 空单元格：不写
                break;
        }
    }

    /// <summary>
    /// 属性值的 XML 转义（工作表名）。
    /// </summary>
    private static void AppendEscapedAttribute(StringBuilder builder, string value)
    {
        foreach (var c in value)
        {
            switch (c)
            {
                case '&':
                    builder.Append("&amp;");
                    break;
                case '<':
                    builder.Append("&lt;");
                    break;
                case '>':
                    builder.Append("&gt;");
                    break;
                case '"':
                    builder.Append("&quot;");
                    break;
                default:
                    AppendXmlSafe(builder, c);
                    break;
            }
        }
    }

    /// <summary>
    /// 文本节点的 XML 转义。XML 1.0 不允许的控制字符按 OOXML 写成 <c>_xHHHH_</c>（POI 同样如此），文本里原有的 <c>_xHHHH_</c>
    /// 写成 <c>_x005F_xHHHH_</c>，读取时还原为原文。<c>XmlWriter</c> 遇到非法字符会抛异常，所以自己处理。
    /// </summary>
    internal static void AppendEscapedText(StringBuilder builder, string value)
    {
        for (var i = 0; i < value.Length; i++)
        {
            var c = value[i];
            switch (c)
            {
                case '&':
                    builder.Append("&amp;");
                    break;
                case '<':
                    builder.Append("&lt;");
                    break;
                case '>':
                    builder.Append("&gt;");
                    break;
                case '_' when XlsxEscapes.IsEscapeAt(value, i):
                    builder.Append("_x005F_");
                    break;
                case '\r':
                    // 裸的回车会被 XML 解析器规范化成换行
                    builder.Append("&#13;");
                    break;
                case '\t' or '\n':
                    builder.Append(c);
                    break;
                default:
                    if (char.IsHighSurrogate(c) && i + 1 < value.Length && char.IsLowSurrogate(value[i + 1]))
                    {
                        builder.Append(c).Append(value[i + 1]);
                        i++;
                    }
                    else
                    {
                        AppendXmlSafe(builder, c);
                    }
                    break;
            }
        }
    }

    private static void AppendXmlSafe(StringBuilder builder, char c)
    {
        if (c < 0x20 || c is '\uFFFE' or '\uFFFF' || char.IsSurrogate(c))
        {
            builder.Append("_x").Append(((int)c).ToString("X4", CultureInfo.InvariantCulture)).Append('_');
        }
        else
        {
            builder.Append(c);
        }
    }

    private sealed class SharedStrings
    {
        private readonly Dictionary<string, int> _index = new(StringComparer.Ordinal);
        private readonly List<string> _values = [];
        private int _references;

        public int Index(string value)
        {
            _references++;
            if (_index.TryGetValue(value, out var existing))
            {
                return existing;
            }
            _index[value] = _values.Count;
            _values.Add(value);
            return _values.Count - 1;
        }

        public string ToXml()
        {
            var text = new StringBuilder(XlsxParts.XmlHeader);
            text.Append(CultureInfo.InvariantCulture,
                $"<sst xmlns=\"{XlsxParts.MainNamespace}\" count=\"{_references}\" uniqueCount=\"{_values.Count}\">");
            foreach (var value in _values)
            {
                text.Append("<si><t xml:space=\"preserve\">");
                AppendEscapedText(text, value);
                text.Append("</t></si>");
            }
            text.Append("</sst>");
            return text.ToString();
        }
    }
}
