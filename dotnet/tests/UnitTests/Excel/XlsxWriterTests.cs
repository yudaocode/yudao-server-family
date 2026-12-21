using System.IO.Compression;
using System.Text;
using Xunit;
using Yudao.Framework.Excel;

namespace Yudao.UnitTests.Excel;

/// <summary>
/// 写出器：用转写自 E2E <c>Workbook</c> 的解析器读回，核对部件、共享字符串、样式、单元格类型、空值、日期序列值与列宽；
/// 用例转写自 Go <c>excel_test.go</c> 与设计文档 §4。
/// </summary>
public class XlsxWriterTests
{
    private static byte[] Write(string sheet, string[] headers, params ExcelCell[][] rows) =>
        XlsxWriter.Write(sheet, headers, rows);

    private static Dictionary<string, string> Unzip(byte[] content)
    {
        using var archive = new ZipArchive(new MemoryStream(content), ZipArchiveMode.Read);
        return archive.Entries.ToDictionary(
            entry => entry.FullName,
            entry =>
            {
                using var reader = new StreamReader(entry.Open(), Encoding.UTF8);
                return reader.ReadToEnd();
            });
    }

    [Fact]
    public void WritesDecimalAndBooleanCells()
    {
        var xml = Unzip(Write("数据", ["金额", "开关"], [ExcelCell.OfDecimal(123.45m), ExcelCell.OfBoolean(true)],
            [ExcelCell.OfDecimal(null), ExcelCell.OfBoolean(false)]))["xl/worksheets/sheet1.xml"];
        Assert.Contains("<c r=\"A2\"><v>123.45</v></c>", xml, StringComparison.Ordinal);
        Assert.Contains("<c r=\"B2\" t=\"b\"><v>1</v></c>", xml, StringComparison.Ordinal);
        Assert.Contains("<c r=\"B3\" t=\"b\"><v>0</v></c>", xml, StringComparison.Ordinal);
        Assert.DoesNotContain("<c r=\"A3\"", xml, StringComparison.Ordinal);
    }

    [Fact]
    public async Task MultiDictResolvesAllLabelsOrWritesEmptyText()
    {
        var converter = new DictConverter(FakeDictSource.Standard());
        await converter.PreloadAsync(["status"], TestContext.Current.CancellationToken);
        var column = ExcelColumn.MultiDict<string[], string>("状态", "status", row => row);
        Assert.Equal("开启、关闭", column.GetCell([" 0", "", "1"], converter).TextValue);
        Assert.Equal("", column.GetCell(["0", "9"], converter).TextValue);
    }

    [Fact]
    public void WritesTheSevenPartsAndOneHeaderRow()
    {
        string[] headers = ["编号", "名称"];
        var files = Unzip(Write("数据", headers));
        string[] parts =
        [
            "[Content_Types].xml", "_rels/.rels", "xl/_rels/workbook.xml.rels", "xl/sharedStrings.xml", "xl/styles.xml",
            "xl/workbook.xml", "xl/worksheets/sheet1.xml",
        ];
        Assert.Equal(parts, files.Keys.Order(StringComparer.Ordinal).ToList());

        var book = new TestWorkbook(Write("数据", headers));
        Assert.Equal("数据", book.Sheet);
        Assert.Equal(headers, book.Header);
        Assert.Empty(book.Data);
        // 没有数据时只有表头一行，列宽 = 表头字节数 + 2
        Assert.Contains("<dimension ref=\"A1:B1\"/>", files["xl/worksheets/sheet1.xml"], StringComparison.Ordinal);
        Assert.Contains("<col min=\"1\" max=\"1\" width=\"8\" customWidth=\"1\"/>", files["xl/worksheets/sheet1.xml"], StringComparison.Ordinal);
    }

    [Fact]
    public void CellTypesAreTextNumberDateAndEmptyIsNotWritten()
    {
        const long id = 9007199254740993;
        string[] headers = ["编号", "名称", "状态", "创建时间"];
        var content = Write(
            "数据 & <列表>",
            headers,
            [ExcelCell.OfLong(id), ExcelCell.OfText("a\u0001_x0041_<b>"), ExcelCell.OfInteger(1), ExcelCell.OfDateTime(new DateTime(2026, 1, 2, 3, 4, 5))],
            [ExcelCell.Empty, ExcelCell.OfText(new string('长', 100)), ExcelCell.OfInteger(null), ExcelCell.OfDateTime(null)],
            [ExcelCell.OfText(""), ExcelCell.OfText(null), ExcelCell.OfInteger(-7), ExcelCell.OfDateTime(new DateTime(2024, 2, 29, 12, 34, 56))]);

        var files = Unzip(content);
        Assert.Contains("name=\"数据 &amp; &lt;列表&gt;\"", files["xl/workbook.xml"], StringComparison.Ordinal);
        var sheetXml = files["xl/worksheets/sheet1.xml"];
        // 编号：表头 6 字节、值 16 字节 → 18；名称：300 字节 → 255 封顶；状态：6 → 8；创建时间：12 与 19 → 21
        foreach (var expected in new[]
        {
            "<col min=\"1\" max=\"1\" width=\"18\" customWidth=\"1\"/>",
            "<col min=\"2\" max=\"2\" width=\"255\" customWidth=\"1\"/>",
            "<col min=\"3\" max=\"3\" width=\"8\" customWidth=\"1\"/>",
            "<col min=\"4\" max=\"4\" width=\"21\" customWidth=\"1\"/>",
            "<dimension ref=\"A1:D4\"/>",
            "<c r=\"A1\" s=\"1\" t=\"s\">",
            "<c r=\"C2\"><v>1</v></c>",
            "<c r=\"D2\" s=\"2\"><v>46024.12783564815</v></c>",
            "<c r=\"D4\" s=\"2\"><v>45351.52425925926</v></c>",
            "<c r=\"C4\"><v>-7</v></c>",
            "<row r=\"3\"><c r=\"B3\" t=\"s\">",
        })
        {
            Assert.Contains(expected, sheetXml, StringComparison.Ordinal);
        }
        // null 不写单元格；空串是内容为空串的共享字符串
        Assert.DoesNotContain("r=\"A3\"", sheetXml, StringComparison.Ordinal);
        Assert.DoesNotContain("r=\"C3\"", sheetXml, StringComparison.Ordinal);
        Assert.DoesNotContain("r=\"D3\"", sheetXml, StringComparison.Ordinal);
        Assert.DoesNotContain("r=\"B4\"", sheetXml, StringComparison.Ordinal);
        Assert.Contains("a_x0001__x005F_x0041_&lt;b&gt;", files["xl/sharedStrings.xml"], StringComparison.Ordinal);
        Assert.Contains("count=\"", files["xl/sharedStrings.xml"], StringComparison.Ordinal);

        // E2E 的 Workbook 能解析：Long 为文本，Integer 为数值，日期为 d，null 为 None
        var book = new TestWorkbook(content);
        Assert.Equal("数据 & <列表>", book.Sheet);
        Assert.Equal(new TestCell("s", "9007199254740993", 0), book.Data[0][0]);
        // 解析器不还原 _xHHHH_，看到的是转义后的文字
        Assert.Equal("a_x0001__x005F_x0041_<b>", book.Data[0][1]!.Text);
        Assert.Equal("n", book.Data[0][2]!.Kind);
        Assert.Equal(1.0, book.Data[0][2]!.Number);
        Assert.Equal("d", book.Data[0][3]!.Kind);
        Assert.Equal(46024.12783564815, book.Data[0][3]!.Number);
        Assert.Null(book.Data[1][0]);
        Assert.Equal(new TestCell("s", new string('长', 100), 0), book.Data[1][1]);
        // 行尾的空单元格没有写，行里的单元格数不超过表头数
        Assert.Equal(2, book.Data[1].Count);
        Assert.Equal(new TestCell("s", "", 0), book.Data[2][0]);
        Assert.Null(book.Data[2][1]);
        Assert.All(book.Rows, row => Assert.True(row.Count <= headers.Length));
    }

    [Fact]
    public void ColumnWidthFollowsUtf8BytesPlusTwoAndCapsAtTwoFiftyFive()
    {
        string[] headers = ["日志主键", "a", "登录时间", "b", "c"];
        var content = Write(
            "数据列表",
            headers,
            [
                ExcelCell.OfLong(9007199254740993),
                ExcelCell.OfText(new string('x', 300)),
                ExcelCell.OfDateTime(new DateTime(2024, 2, 29, 12, 34, 56)),
                ExcelCell.OfDateTime(new DateTime(2024, 1, 5, 10, 0, 0)),
                ExcelCell.OfInteger(12345),
            ]);
        var sheetXml = Unzip(content)["xl/worksheets/sheet1.xml"];
        // 日志主键 12 字节与值 16 字节 → 18；300 → 255；登录时间 12 与 2024-02-29T12:34:56 的 19 → 21；秒为 0 省略秒 2024-01-05T10:00 的 16 → 18；12345 → 7
        string[] widths = ["18", "255", "21", "18", "7"];
        for (var i = 0; i < widths.Length; i++)
        {
            Assert.Contains($"<col min=\"{i + 1}\" max=\"{i + 1}\" width=\"{widths[i]}\" customWidth=\"1\"/>", sheetXml, StringComparison.Ordinal);
        }
    }

    [Fact]
    public void StylesMatchTheEndToEndReader()
    {
        var styles = Unzip(Write("数据", ["a"]))["xl/styles.xml"];
        Assert.Contains(@"<numFmt numFmtId=""164"" formatCode=""yyyy\-mm\-dd\ hh:mm:ss""/>", styles, StringComparison.Ordinal);
        Assert.Contains("<cellXfs count=\"3\">", styles, StringComparison.Ordinal);
        Assert.Contains("<name val=\"宋体\"/>", styles, StringComparison.Ordinal);
        Assert.Contains("<fgColor indexed=\"22\"/>", styles, StringComparison.Ordinal);
        Assert.Contains("<alignment horizontal=\"center\" vertical=\"center\" wrapText=\"1\"/>", styles, StringComparison.Ordinal);
    }

    [Theory]
    [InlineData(2024, 2, 29, 12, 34, 56, 0, "45351.52425925926")]
    [InlineData(2026, 1, 2, 3, 4, 5, 0, "46024.12783564815")]
    [InlineData(1900, 3, 1, 0, 0, 0, 0, "61")]
    [InlineData(2026, 12, 8, 12, 0, 0, 0, "46364.5")]
    public void SerialMatchesPoiGetExcelDate(int year, int month, int day, int hour, int minute, int second, int millisecond, string expected)
    {
        var value = new DateTime(year, month, day, hour, minute, second, millisecond);
        Assert.Equal(expected, JavaDateTimeText.ToExcelSerialText(value));
    }

    [Theory]
    [InlineData(2026, 1, 2, 3, 4, 0, 0, "2026-01-02T03:04")]
    [InlineData(2026, 1, 2, 3, 4, 5, 0, "2026-01-02T03:04:05")]
    [InlineData(2026, 1, 2, 3, 4, 0, 120, "2026-01-02T03:04:00.120")]
    [InlineData(2026, 1, 2, 3, 4, 5, 123, "2026-01-02T03:04:05.123")]
    public void LocalDateTimeToStringOmitsZeroSeconds(int year, int month, int day, int hour, int minute, int second, int millisecond, string expected)
    {
        Assert.Equal(expected, JavaDateTimeText.ToLocalDateTimeString(new DateTime(year, month, day, hour, minute, second, millisecond)));
    }

    [Fact]
    public void LocalDateTimeToStringUsesMicrosAndNanosWhenPresent()
    {
        var micros = new DateTime(2026, 1, 2, 3, 4, 5).AddTicks(1_234_560);
        Assert.Equal("2026-01-02T03:04:05.123456", JavaDateTimeText.ToLocalDateTimeString(micros));
        var nanos = new DateTime(2026, 1, 2, 3, 4, 5).AddTicks(1_234_567);
        Assert.Equal("2026-01-02T03:04:05.123456700", JavaDateTimeText.ToLocalDateTimeString(nanos));
    }

    [Theory]
    [InlineData(0, "A")]
    [InlineData(25, "Z")]
    [InlineData(26, "AA")]
    [InlineData(701, "ZZ")]
    [InlineData(702, "AAA")]
    [InlineData(16383, "XFD")]
    public void ColumnNamesAndIndexesRoundTrip(int index, string name)
    {
        Assert.Equal(name, XlsxWriter.ColumnName(index));
        Assert.True(XlsxReader.TryColumnIndex(name + "12", out var parsed));
        Assert.Equal(index, parsed);
    }

    [Fact]
    public void TextOver32767CharactersIsRejectedButExactlyThatIsAllowed()
    {
        string[] headers = ["内容"];
        Assert.NotEmpty(Write("数据", headers, [ExcelCell.OfText(new string('a', 32767))]));
        Assert.Throws<ExcelException>(() => Write("数据", headers, [ExcelCell.OfText(new string('a', 32768))]));
        // 按 UTF-16 码元计：16384 个表情符号是 32768 个码元
        Assert.Throws<ExcelException>(() => Write("数据", headers, [ExcelCell.OfText(string.Concat(Enumerable.Repeat("😀", 16384)))]));
        Assert.Throws<ExcelException>(() => Write("数据", [new string('h', 32768)]));
    }

    [Fact]
    public void SurrogatePairsAreKeptAndLoneSurrogatesAreEscaped()
    {
        var content = Write("数据", ["内容"], [ExcelCell.OfText("😀\ud800x\uffff")]);
        var shared = Unzip(content)["xl/sharedStrings.xml"];
        Assert.Contains("😀_xD800_x_xFFFF_", shared, StringComparison.Ordinal);
        var book = new TestWorkbook(content);
        Assert.Equal("😀_xD800_x_xFFFF_", book.Data[0][0]!.Text);
    }

    [Fact]
    public void CarriageReturnSurvivesAsACharacterReference()
    {
        var content = Write("数据", ["内容"], [ExcelCell.OfText("a\r\nb\tc")]);
        var book = new TestWorkbook(content);
        Assert.Equal("a\r\nb\tc", book.Data[0][0]!.Text);
    }

    [Fact]
    public void RepeatedStringsShareOneEntry()
    {
        var content = Write("数据", ["状态"], [ExcelCell.OfText("开启")], [ExcelCell.OfText("开启")], [ExcelCell.OfText("关闭")]);
        var shared = Unzip(content)["xl/sharedStrings.xml"];
        Assert.Contains("count=\"4\" uniqueCount=\"3\"", shared, StringComparison.Ordinal);
    }

    [Fact]
    public void RowWithWrongWidthIsRejected()
    {
        Assert.Throws<ArgumentException>(() => Write("数据", ["a", "b"], [ExcelCell.OfText("x")]));
    }

    [Fact]
    public void OnlyTheSharedStringsStyleIsImplemented()
    {
        string[] headers = ["a"];
        Assert.Throws<ArgumentOutOfRangeException>(() => XlsxWriter.Write("数据", headers, [], (ExcelWriteStyle)1));
    }

    [Fact]
    public void SameInputProducesSameBytes()
    {
        string[] headers = ["a"];
        Assert.Equal(Write("数据", headers, [ExcelCell.OfText("x")]), Write("数据", headers, [ExcelCell.OfText("x")]));
    }
}
