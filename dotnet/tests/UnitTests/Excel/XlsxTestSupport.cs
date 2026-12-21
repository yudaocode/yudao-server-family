using System.Globalization;
using System.IO.Compression;
using System.Text;
using System.Xml.Linq;
using Xunit;

namespace Yudao.UnitTests.Excel;

/// <summary>一个单元格：<c>s</c> 文本、<c>n</c> 数值、<c>d</c> 日期格式的数值（E2E <c>Workbook</c> 的三种类型）。</summary>
internal sealed record TestCell(string Kind, string Text, double Number);

/// <summary>
/// 转写自 E2E <c>test_excel.py</c> 的 <c>Workbook</c>：生成的 xlsx 必须能被它解析。只有一个工作表；读 <c>xl/sharedStrings.xml</c>、
/// <c>xl/styles.xml</c>、<c>xl/worksheets/sheet1.xml</c>；每个单元格都必须有 <c>&lt;v&gt;</c>；<c>t="s"</c> 取共享字符串，样式的数字格式码
/// 是 <c>yyyy\-mm\-dd\ hh:mm:ss</c> 的为日期，其余为数值；没有单元格为 null。
/// </summary>
internal sealed class TestWorkbook
{
    private static readonly XNamespace M = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";

    public TestWorkbook(byte[] content)
    {
        using var archive = new ZipArchive(new MemoryStream(content), ZipArchiveMode.Read);
        var workbook = Load(archive, "xl/workbook.xml");
        var sheets = workbook.Root!.Element(M + "sheets")!.Elements(M + "sheet").ToList();
        Assert.Single(sheets);
        Sheet = (string)sheets[0].Attribute("name")!;
        var shared = Load(archive, "xl/sharedStrings.xml").Root!.Elements(M + "si")
            .Select(item => string.Concat(item.Descendants(M + "t").Select(node => node.Value)))
            .ToList();
        var styles = Load(archive, "xl/styles.xml").Root!;
        var dateFormats = styles.Elements(M + "numFmts").Elements(M + "numFmt")
            .Where(format => (string?)format.Attribute("formatCode") == @"yyyy\-mm\-dd\ hh:mm:ss")
            .Select(format => (string)format.Attribute("numFmtId")!)
            .ToHashSet(StringComparer.Ordinal);
        var dateStyles = styles.Element(M + "cellXfs")!.Elements(M + "xf")
            .Select((xf, index) => (xf, index))
            .Where(item => dateFormats.Contains((string?)item.xf.Attribute("numFmtId") ?? ""))
            .Select(item => item.index.ToString(System.Globalization.CultureInfo.InvariantCulture))
            .ToHashSet(StringComparer.Ordinal);
        var sheet = Load(archive, "xl/worksheets/sheet1.xml").Root!;
        foreach (var row in sheet.Element(M + "sheetData")!.Elements(M + "row"))
        {
            var cells = new Dictionary<int, TestCell>();
            foreach (var cell in row.Elements(M + "c"))
            {
                var reference = (string)cell.Attribute("r")!;
                var index = 0;
                foreach (var letter in reference.TakeWhile(char.IsAsciiLetterUpper))
                {
                    index = (index * 26) + letter - 'A' + 1;
                }
                var value = cell.Element(M + "v")!.Value;
                if ((string?)cell.Attribute("t") == "s")
                {
                    cells[index - 1] = new TestCell("s", shared[int.Parse(value, System.Globalization.CultureInfo.InvariantCulture)], 0);
                }
                else
                {
                    var number = double.Parse(value, System.Globalization.CultureInfo.InvariantCulture);
                    var kind = dateStyles.Contains((string?)cell.Attribute("s") ?? "") ? "d" : "n";
                    cells[index - 1] = new TestCell(kind, value, number);
                }
            }
            var width = cells.Count == 0 ? 0 : cells.Keys.Max() + 1;
            Rows.Add(Enumerable.Range(0, width).Select(i => cells.GetValueOrDefault(i)).ToList());
        }
    }

    public string Sheet { get; }

    public List<List<TestCell?>> Rows { get; } = [];

    public List<string> Header => Rows[0].Select(cell => cell!.Text).ToList();

    public List<List<TestCell?>> Data => Rows.Skip(1).ToList();

    private static XDocument Load(ZipArchive archive, string name)
    {
        using var stream = archive.GetEntry(name)?.Open() ?? throw new InvalidOperationException("缺少部件 " + name);
        return XDocument.Load(stream);
    }
}

/// <summary>手工拼 xlsx 的辅助：自由决定部件、共享字符串与各工作表的 sheetData。</summary>
internal static class XlsxBuilder
{
    public const string Ns = "xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"";

    private const string RelNs = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";

    /// <summary>
    /// 各工作表的 sheetData 内容；<paramref name="shared"/> 为 null 时不写 sharedStrings.xml（E2E 的 <c>xlsx()</c> 就是这样）。
    /// 工作表用绝对路径的关系目标（/xl/worksheets/sN.xml）。
    /// </summary>
    public static byte[] Build(string[]? shared, params string[] sheets)
    {
        var parts = new List<(string Name, string Content)>
        {
            ("_rels/.rels", $"<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"><Relationship Id=\"rId1\" Type=\"{RelNs}/officeDocument\" Target=\"xl/workbook.xml\"/></Relationships>"),
        };
        var book = new StringBuilder($"<workbook {Ns} xmlns:r=\"{RelNs}\"><sheets>");
        var rels = new StringBuilder("<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">");
        for (var i = 0; i < sheets.Length; i++)
        {
            var n = i + 1;
            book.Append(CultureInfo.InvariantCulture, $"<sheet name=\"S{n}\" sheetId=\"{n}\" r:id=\"rId{n}\"/>");
            rels.Append(CultureInfo.InvariantCulture,
                $"<Relationship Id=\"rId{n}\" Type=\"{RelNs}/worksheet\" Target=\"/xl/worksheets/s{n}.xml\"/>");
            parts.Add(($"xl/worksheets/s{n}.xml", $"<worksheet {Ns}><sheetData>{sheets[i]}</sheetData></worksheet>"));
        }
        book.Append("</sheets></workbook>");
        rels.Append("</Relationships>");
        parts.Add(("xl/workbook.xml", book.ToString()));
        parts.Add(("xl/_rels/workbook.xml.rels", rels.ToString()));
        if (shared is not null)
        {
            parts.Add(("xl/sharedStrings.xml", $"<sst {Ns}>{string.Concat(shared)}</sst>"));
        }
        return Zip(parts.Select(part => (part.Name, Encoding.UTF8.GetBytes(part.Content))));
    }

    public static byte[] Zip(IEnumerable<(string Name, byte[] Content)> parts, CompressionLevel level = CompressionLevel.Optimal)
    {
        using var buffer = new MemoryStream();
        using (var archive = new ZipArchive(buffer, ZipArchiveMode.Create, leaveOpen: true))
        {
            foreach (var (name, content) in parts)
            {
                var entry = archive.CreateEntry(name, level);
                using var stream = entry.Open();
                stream.Write(content);
            }
        }
        return buffer.ToArray();
    }

    /// <summary>一个行内字符串单元格。</summary>
    public static string Inline(string reference, string text) =>
        $"<c r=\"{reference}\" t=\"inlineStr\"><is><t xml:space=\"preserve\">{System.Security.SecurityElement.Escape(text)}</t></is></c>";

    public static string Row(int number, params string[] cells) => $"<row r=\"{number}\">{string.Concat(cells)}</row>";

    /// <summary>把若干行拼成一个工作表的 sheetData。</summary>
    public static string Rows(params string[] rows) => string.Concat(rows);
}
