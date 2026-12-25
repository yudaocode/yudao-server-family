using System.Text;
using Xunit;
using Yudao.Framework.Excel;
using static Yudao.UnitTests.Excel.XlsxBuilder;

namespace Yudao.UnitTests.Excel;

/// <summary>
/// 读取器：规则同 Go <c>read.go</c> / Rust <c>reader.rs</c>（读全部工作表、按表头文字匹配、autoTrim、空行跳过、严格 XML、Long 转换失败整体失败）；
/// 共享字符串、<c>inlineStr</c>、没有 styles 与 sharedStrings 的 E2E 上传格式都要能读。
/// </summary>
public class XlsxReaderTests
{
    private static readonly byte[] Png = [1, 2, 3, 0xFF];

    private static List<ExcelRow> Read(byte[] content, ExcelReadOptions? options = null) => [.. XlsxReader.Read(content, options)];

    /// <summary>一个工作表：表头「名称」，一行数据 x。</summary>
    private static byte[] Simple() => Build(null, Rows(Row(1, Inline("A1", "名称")), Row(2, Inline("A2", "x"))));

    [Fact]
    public void ReadsSheetsHeadersAndCellTypes()
    {
        string[] shared =
        [
            "<si><t>登录名称</t></si>",
            "<si><r><t>部门</t></r><r><t>编号</t></r><rPh><t>ぶ</t></rPh></si>",
            "<si><t xml:space=\"preserve\">  yunai  </t></si>",
            "<si><t>男</t></si>",
            "<si><t>   </t></si>",
        ];
        var first =
            "<row r=\"1\"><c r=\"A1\" t=\"s\"><v>0</v></c><c r=\"B1\" t=\"s\"><v>1</v></c><c r=\"C1\" t=\"inlineStr\"><is><t>性别</t></is></c>"
            + "<c r=\"D1\" t=\"inlineStr\"><is><t>登录名称</t></is></c></row>"
            + "<row r=\"2\"><c r=\"A2\" t=\"s\"><v>2</v></c><c r=\"B2\"><v>1.9E1</v></c><c r=\"C2\" t=\"s\"><v>3</v></c><c r=\"D2\" t=\"str\"><v>second</v></c></row>"
            + "<row r=\"3\"><c r=\"A3\" t=\"s\"><v>4</v></c><c r=\"C3\" t=\"e\"><v>#N/A</v></c></row>"
            + "<row r=\"5\"><c t=\"b\"><v>1</v></c><c><v>0.000123</v></c><c t=\"inlineStr\"><is><t>15601691300</t></is></c></row>";
        // 第二个工作表的表头与第一个不同；只有表头的工作表没有数据
        var second = "<row r=\"1\"><c r=\"B1\" t=\"inlineStr\"><is><t>登录名称</t></is></c></row>"
            + "<row r=\"2\"><c r=\"B2\" t=\"inlineStr\"><is><t>other</t></is></c></row>";
        var third = "<row r=\"1\"><c r=\"A1\" t=\"inlineStr\"><is><t>x</t></is></c></row>";

        var rows = Read(Build(shared, first, second, third));
        Assert.Equal(4, rows.Count);

        // 同名表头取第一列；文本去首尾空白
        Assert.Equal("yunai", rows[0].GetString("登录名称"));
        Assert.Equal(19L, rows[0].GetLong("部门编号"));
        Assert.Equal("男", rows[0].GetText("性别"));
        Assert.Null(rows[1].GetString("登录名称"));
        Assert.Equal("#N/A", rows[1].GetString("性别"));
        Assert.Equal("true", rows[2].GetString("登录名称"));
        Assert.Equal("0.000123", rows[2].GetString("部门编号"));
        Assert.Equal(15601691300L, rows[2].GetLong("性别"));
        Assert.Equal("other", rows[3].GetString("登录名称"));
        Assert.Null(rows[3].GetLong("部门编号"));
        Assert.Null(rows[0].GetString("不存在的列"));
    }

    [Theory]
    [InlineData("#N/A")]
    [InlineData("#DIV/0!")]
    public void ErrorCellsKeepTextAndRejectNumericConversion(string error)
    {
        var sheet = Rows(Row(1, Inline("A1", "账号"), Inline("B1", "部门编号")),
            Row(2, $"<c r=\"A2\" t=\"e\"><v>{error}</v></c>", $"<c r=\"B2\" t=\"e\"><v>{error}</v></c>"));
        var row = Assert.Single(Read(Build(null, sheet)));
        Assert.Equal(error, row.GetString("账号"));
        Assert.Throws<ExcelException>(() => row.GetLong("部门编号"));
    }

    [Fact]
    public void ReadsTheEndToEndUploadFormatWithoutStylesOrSharedStrings()
    {
        // E2E xlsx()：行内字符串带 xml:space="preserve"，值为 None 时不写单元格，没有 styles 与 sharedStrings
        var content = Build(
            null,
            Rows(
                Row(1, Inline("A1", "登录名称"), Inline("B1", "用户名称"), Inline("C1", "部门编号")),
                Row(2, Inline("A2", " yunai "), Inline("C2", "1"))));
        var rows = Read(content);
        var row = Assert.Single(rows);
        Assert.Equal("yunai", row.GetString("登录名称"));
        Assert.Null(row.GetString("用户名称"));
        Assert.Equal("1", row.GetString("部门编号"));
        Assert.Equal(1L, row.GetLong("部门编号"));
    }

    [Fact]
    public void NumericCellsKeepTheirTextAndConvertLikeBigDecimal()
    {
        var content = Build(
            null,
            Rows(
                Row(1, Inline("A1", "手机号码"), Inline("B1", "编号"), Inline("C1", "小数"), Inline("D1", "负数")),
                "<row r=\"2\"><c r=\"A2\"><v>1.5601691300E10</v></c><c r=\"B2\" t=\"n\"><v>  42  </v></c><c r=\"C2\"><v>1234.5678</v></c><c r=\"D2\"><v>-7.9</v></c></row>"));
        var row = Assert.Single(Read(content));
        Assert.Equal("15601691300", row.GetString("手机号码"));
        Assert.Equal(15601691300L, row.GetLong("手机号码"));
        Assert.Equal("42", row.GetString("编号"));
        Assert.Equal("1234.5678", row.GetString("小数"));
        Assert.Equal(1234L, row.GetLong("小数"));
        Assert.Equal(-7L, row.GetLong("负数"));
        // 字典列只认文本单元格
        Assert.Null(row.GetText("手机号码"));
    }

    [Fact]
    public void LongConversionFailureIsAnExceptionNotARowFailure()
    {
        var content = Build(
            null,
            Rows(
                Row(1, Inline("A1", "部门编号")),
                Row(2, Inline("A2", "1.5x")),
                "<row r=\"3\"><c r=\"A3\" t=\"b\"><v>1</v></c></row>",
                Row(4, Inline("A4", "100.0"))));
        var rows = Read(content);
        Assert.Equal(3, rows.Count);
        Assert.Throws<ExcelException>(() => rows[0].GetLong("部门编号"));
        Assert.Throws<ExcelException>(() => rows[1].GetLong("部门编号"));
        Assert.Equal("1.5x", rows[0].GetString("部门编号"));
        // 文本同样按 BigDecimal 取整数部分
        Assert.Equal(100L, rows[2].GetLong("部门编号"));
    }

    [Fact]
    public void BlankRowsAreSkippedAndTheHeaderIsTheFirstRowElement()
    {
        var content = Build(
            null,
            Rows(
                Row(1, Inline("A1", "名称")),
                "<row r=\"2\"><c r=\"A2\" t=\"inlineStr\"><is><t>   </t></is></c></row>",
                "<row r=\"3\"/>",
                Row(7, Inline("A7", "x"))));
        var rows = Read(content);
        Assert.Equal("x", Assert.Single(rows).GetString("名称"));
    }

    [Fact]
    public void CellsWithoutReferenceAdvanceInOrderAndGapsAreEmpty()
    {
        var content = Build(
            null,
            Rows(
                "<row><c t=\"inlineStr\"><is><t>a</t></is></c><c t=\"inlineStr\"><is><t>b</t></is></c><c r=\"E1\" t=\"inlineStr\"><is><t>e</t></is></c><c t=\"inlineStr\"><is><t>f</t></is></c></row>",
                "<row><c t=\"inlineStr\"><is><t>1</t></is></c><c t=\"inlineStr\"><is><t>2</t></is></c><c r=\"E2\" t=\"inlineStr\"><is><t>5</t></is></c><c t=\"inlineStr\"><is><t>6</t></is></c></row>"));
        var row = Assert.Single(Read(content));
        Assert.Equal("1", row.GetString("a"));
        Assert.Equal("2", row.GetString("b"));
        Assert.Equal("5", row.GetString("e"));
        Assert.Equal("6", row.GetString("f"));
    }

    [Fact]
    public void EscapedControlCharactersAreRestoredInSharedAndInlineStrings()
    {
        string[] shared = ["<si><t>名称</t></si>", "<si><t>a_x0001_b_x005F_x0041_c</t></si>"];
        var content = Build(
            shared,
            "<row r=\"1\"><c r=\"A1\" t=\"s\"><v>0</v></c><c r=\"B1\" t=\"inlineStr\"><is><t>其它</t></is></c></row>"
            + "<row r=\"2\"><c r=\"A2\" t=\"s\"><v>1</v></c><c r=\"B2\" t=\"inlineStr\"><is><t>x_x000D_y</t></is></c></row>");
        var row = Assert.Single(Read(content));
        Assert.Equal("a\u0001b_x0041_c", row.GetString("名称"));
        Assert.Equal("x\ry", row.GetString("其它"));
    }

    [Fact]
    public void UnsupportedCellTypeAndBadSharedIndexFailTheWholeFile()
    {
        Assert.Throws<ExcelException>(() => Read(Build(null, "<row r=\"1\"><c r=\"A1\" t=\"x\"><v>1</v></c></row>")));
        Assert.Throws<ExcelException>(() => Read(Build(null, "<row r=\"1\"><c r=\"A1\" t=\"s\"><v>7</v></c></row>")));
        Assert.Throws<ExcelException>(() => Read(Build([], "<row r=\"1\"><c r=\"A1\" t=\"s\"><v>abc</v></c></row>")));
        Assert.Throws<ExcelException>(() => Read(Build(null, "<row r=\"1\"><c r=\"A1\"><v>not-a-number</v></c></row>")));
        Assert.Throws<ExcelException>(() => Read(Build(null, "<row r=\"1\"><c r=\"XFE1\" t=\"inlineStr\"><is><t>a</t></is></c></row>")));
        Assert.Throws<ExcelException>(() => Read(Build(null, "<row r=\"1\"><c r=\"123\" t=\"inlineStr\"><is><t>a</t></is></c></row>")));
    }

    [Fact]
    public void BrokenSecondSheetFailsTheWholeFileEvenWhenTheFirstIsValid()
    {
        var good = Row(1, Inline("A1", "a"));
        Assert.Throws<ExcelException>(() => Read(Build(null, good, "<row r=\"1\"><c r=\"A1\"><v>1</v></row></c>")));
    }

    [Fact]
    public void EveryXmlPartIsCheckedButOtherPartsAreNot()
    {
        var parts = new List<(string Name, byte[] Content)> { ("xl/media/image1.png", Png) };
        parts.AddRange(UnzipParts(Simple()));
        Assert.Single(Read(Zip(parts)));

        var broken = UnzipParts(Simple());
        broken.Add(("docProps/app.xml", Encoding.UTF8.GetBytes("<Properties><a></Properties>")));
        Assert.Throws<ExcelException>(() => Read(Zip(broken)));
    }

    [Fact]
    public void DoctypeIsProhibited()
    {
        var parts = UnzipParts(Simple());
        parts.Add(("docProps/custom.xml", Encoding.UTF8.GetBytes("<!DOCTYPE x [<!ENTITY e \"boom\">]><x>&e;</x>")));
        Assert.Throws<ExcelException>(() => Read(Zip(parts)));
    }

    [Fact]
    public void NonWorksheetRelationshipsAreNotRead()
    {
        // 图表页：关系类型不是 worksheet，不读（目标文件不存在也不报错）
        var parts = UnzipParts(Simple());
        var book = Encoding.UTF8.GetString(parts.Single(part => part.Name == "xl/workbook.xml").Content)
            .Replace("</sheets>", "<sheet name=\"图表\" sheetId=\"9\" r:id=\"rId9\"/></sheets>", StringComparison.Ordinal);
        var rels = Encoding.UTF8.GetString(parts.Single(part => part.Name == "xl/_rels/workbook.xml.rels").Content)
            .Replace("</Relationships>", "<Relationship Id=\"rId9\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/chartsheet\" Target=\"chartsheets/sheet1.xml\"/></Relationships>", StringComparison.Ordinal);
        var replaced = parts.Select(part => part.Name switch
        {
            "xl/workbook.xml" => (part.Name, Encoding.UTF8.GetBytes(book)),
            "xl/_rels/workbook.xml.rels" => (part.Name, Encoding.UTF8.GetBytes(rels)),
            _ => part,
        });
        Assert.Equal("x", Assert.Single(Read(Zip(replaced))).GetString("名称"));
    }

    [Fact]
    public void RelativeTargetsAndMissingWorksheetPartsAreResolved()
    {
        var parts = UnzipParts(Simple());
        var rels = Encoding.UTF8.GetString(parts.Single(part => part.Name == "xl/_rels/workbook.xml.rels").Content)
            .Replace("Target=\"/xl/worksheets/s1.xml\"", "Target=\"worksheets/../worksheets/s1.xml\"", StringComparison.Ordinal);
        var replaced = parts.Select(part => part.Name == "xl/_rels/workbook.xml.rels" ? (part.Name, Encoding.UTF8.GetBytes(rels)) : part).ToList();
        Assert.Equal("x", Assert.Single(Read(Zip(replaced))).GetString("名称"));

        var missing = parts.Where(part => part.Name != "xl/worksheets/s1.xml");
        Assert.Throws<ExcelException>(() => Read(Zip(missing)));
    }

    [Fact]
    public void HeadersThatDoNotMatchGiveNullFields()
    {
        var rows = Read(Build(null, Rows(Row(1, Inline("A1", "别的表头")), Row(2, Inline("A2", "x")))));
        var row = Assert.Single(rows);
        Assert.Null(row.GetString("登录名称"));
        Assert.Null(row.GetLong("部门编号"));
        Assert.Equal("x", row.GetString("别的表头"));
    }

    [Fact]
    public void TheFormatIsRecognizedByTheLeadingBytes()
    {
        Assert.Empty(Read([]));
        var xls = Assert.Throws<ExcelException>(() => Read([0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1, 0x00]));
        Assert.Contains("不支持 xls", xls.Message, StringComparison.Ordinal);
        Assert.Throws<ExcelException>(() => Read(Encoding.UTF8.GetBytes("PK\u0003\u0004 not a zip")));
        // 文件头不完整的都是 CSV
        Assert.Equal("1", Assert.Single(Read(Encoding.UTF8.GetBytes("PK\n1"))).GetString("PK"));
        Assert.Equal("2", Assert.Single(Read([0xD0, 0xCF, 0x11, 0xE0, .. "a,b\n1,2"u8])).GetString("b"));
        Assert.Empty(Read([0x50]));
    }

    [Fact]
    public void RowAndCellLimitsAreEnforced()
    {
        var content = Build(null, Rows(Row(1, Inline("A1", "名称")), Row(2, Inline("A2", "a")), Row(3, Inline("A3", "b"))));
        Assert.Equal(2, Read(content, new ExcelReadOptions { MaxRows = 3 }).Count);
        Assert.Throws<ExcelException>(() => Read(content, new ExcelReadOptions { MaxRows = 2 }));
        Assert.Equal(2, Read(content, new ExcelReadOptions { MaxCells = 3 }).Count);
        Assert.Throws<ExcelException>(() => Read(content, new ExcelReadOptions { MaxCells = 2 }));
    }

    [Fact]
    public void ReadsFromAStreamWithoutClosingIt()
    {
        using var stream = new MemoryStream(Simple());
        Assert.Single(XlsxReader.Read(stream));
        Assert.True(stream.CanRead);
    }

    [Fact]
    public void WrittenFilesReadBackWithTextAndControlCharactersRestored()
    {
        string[] headers = ["编号", "名称", "状态", "创建时间"];
        ExcelCell[][] data =
        [
            [ExcelCell.OfLong(9007199254740993), ExcelCell.OfText("a\u0001_x0041_<b>"), ExcelCell.OfInteger(1), ExcelCell.OfDateTime(new DateTime(2026, 1, 2, 3, 4, 5))],
            [ExcelCell.Empty, ExcelCell.OfText(new string('长', 100)), ExcelCell.OfInteger(null), ExcelCell.OfDateTime(null)],
        ];
        var rows = Read(XlsxWriter.Write("数据", headers, data));
        Assert.Equal(2, rows.Count);
        Assert.Equal("a\u0001_x0041_<b>", rows[0].GetString("名称"));
        Assert.Equal(9007199254740993L, rows[0].GetLong("编号"));
        Assert.Equal("1", rows[0].GetString("状态"));
        Assert.Null(rows[0].GetText("状态"));
        // 日期按数值读
        Assert.Equal("46024.12783564815", rows[0].GetString("创建时间"));
        Assert.Null(rows[1].GetLong("编号"));
        Assert.Equal(new string('长', 100), rows[1].GetText("名称"));
    }

    [Fact]
    public void ReadsLeadingWhitespaceAndUnicodeSpacesLikeJavaTrim()
    {
        // Java String#trim 只去不大于 U+0020 的字符：U+00A0 不去，制表符与换行去
        var content = Build(null, Rows(Row(1, Inline("A1", "名称")), Row(2, Inline("A2", "\t\n x\u00A0 \t"))));
        Assert.Equal("x\u00A0", Assert.Single(Read(content)).GetString("名称"));
    }

    private static List<(string Name, byte[] Content)> UnzipParts(byte[] content)
    {
        using var archive = new System.IO.Compression.ZipArchive(new MemoryStream(content), System.IO.Compression.ZipArchiveMode.Read);
        return archive.Entries.Select(entry =>
        {
            using var stream = entry.Open();
            using var buffer = new MemoryStream();
            stream.CopyTo(buffer);
            return (entry.FullName, buffer.ToArray());
        }).ToList();
    }
}
