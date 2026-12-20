using System.Text;
using Xunit;
using Yudao.Module.Infra.File.FileType;

namespace Yudao.UnitTests.FileType;

/// <summary>
/// 文件类型识别与 Java <c>FileTypeUtils</c>（Tika 3.3.1 tika-core）逐条比对：用例表由 Java 探针实跑生成，期望值全部来自 Java。
/// </summary>
public class FileTypeUtilsTests
{
    private const int ExpectedDetectCases = 2210;
    private const int ExpectedMagicSamples = 4235;

    private static void AssertNoMismatch(List<string> mismatches, string what)
    {
        if (mismatches.Count > 0)
        {
            Assert.Fail(what + " 不一致 " + mismatches.Count + " 条，前 40 条：\n" + string.Join("\n", mismatches.Take(40)));
        }
    }

    /// <summary>逐条比对 GetMimeType 与 Java 的 <c>tika.detect(data[, name])</c>。</summary>
    [Fact]
    public void DetectMatchesTika()
    {
        var corpus = FileTypeTestData.LoadCorpus();
        var rows = FileTypeTestData.ReadTsv("detect_cases.tsv");
        Assert.Equal(ExpectedDetectCases, rows.Count);
        var mismatches = new List<string>();
        foreach (var row in rows)
        {
            var (id, rawName, want) = (row[0], row[1], row[2]);
            var data = corpus[id];
            var name = FileTypeTestData.Unescape(rawName);
            var got = FileTypeUtils.GetMimeType(data, name);
            if (got != want)
            {
                mismatches.Add($"GetMimeType({id}, {rawName}) = {got}，Java 为 {want}");
            }
        }
        AssertNoMismatch(mismatches, "GetMimeType(data, name)");
    }

    /// <summary>为 Tika 的每一条 magic 合成命中样本及其变体（截断、前缀、后接 HTML），覆盖全部 magic 的写法以及优先级、长度排序。</summary>
    [Fact]
    public void MagicSamplesMatchTika()
    {
        var text = FileTypeTestData.ReadGzipText("magic_samples.tsv.gz");
        var lines = text.TrimEnd('\n').Split('\n');
        Assert.Equal(ExpectedMagicSamples, lines.Length);
        var mismatches = new List<string>();
        foreach (var line in lines)
        {
            var row = line.Split('\t');
            var data = Convert.FromHexString(row[0]);
            var got = FileTypeUtils.GetMimeType(data, null);
            if (got != row[2])
            {
                mismatches.Add($"GetMimeType({row[0]}) = {got}，Java 为 {row[2]}");
            }
        }
        AssertNoMismatch(mismatches, "magic 样本");
    }

    /// <summary>对应 <c>getMineType(String)</c>。</summary>
    [Fact]
    public void DetectByNameMatchesTika()
    {
        var rows = FileTypeTestData.ReadTsv("name_cases.tsv");
        Assert.True(rows.Count > 100, "name 用例条数异常: " + rows.Count);
        var mismatches = new List<string>();
        foreach (var row in rows)
        {
            var got = FileTypeUtils.GetMimeTypeByName(FileTypeTestData.Unescape(row[0]));
            if (got != row[1])
            {
                mismatches.Add($"GetMimeTypeByName({row[0]}) = {got}，Java 为 {row[1]}");
            }
        }
        AssertNoMismatch(mismatches, "GetMimeTypeByName");
    }

    /// <summary>对应 <c>getExtension</c>、<c>isImage</c>、<c>isScriptable</c>；Java 返回 null 的（格式非法）这里也返回 null。</summary>
    [Fact]
    public void ExtensionMatchesTika()
    {
        var rows = FileTypeTestData.ReadTsv("ext_cases.tsv");
        Assert.True(rows.Count > 50, "ext 用例条数异常: " + rows.Count);
        var mismatches = new List<string>();
        foreach (var row in rows)
        {
            var mime = FileTypeTestData.Unescape(row[0]);
            var wantExt = FileTypeTestData.Unescape(row[1]);
            var gotExt = FileTypeUtils.GetExtension(mime);
            var gotImage = FileTypeUtils.IsImage(mime);
            var gotScriptable = FileTypeUtils.IsScriptable(mime);
            if (mime is null)
            {
                // Java 对 null 的 getExtension 结果以用例表为准，这里同样比对
                if (gotExt != wantExt || row[2] != "false" || row[3] != "false" || gotImage || gotScriptable)
                {
                    mismatches.Add($"null: Extension={gotExt} IsImage={gotImage} IsScriptable={gotScriptable}，Java 为 {row[1]} {row[2]} {row[3]}");
                }
                continue;
            }
            if (gotExt != wantExt || (row[2] == "true") != gotImage || (row[3] == "true") != gotScriptable)
            {
                mismatches.Add($"{row[0]}: Extension={gotExt} IsImage={gotImage} IsScriptable={gotScriptable}，Java 为 {row[1]} {row[2]} {row[3]}");
            }
        }
        AssertNoMismatch(mismatches, "GetExtension/IsImage/IsScriptable");
    }

    /// <summary>XmlRootExtractor：小片段在 JDK 内置 Xerces 下的根元素，<c>{命名空间}本地名</c> 或 NULL。</summary>
    [Fact]
    public void XmlRootMatchesXerces()
    {
        var rows = FileTypeTestData.ReadTsv("xml_root_cases.tsv");
        Assert.True(rows.Count > 50, "xml 用例条数异常: " + rows.Count);
        var mismatches = new List<string>();
        foreach (var row in rows)
        {
            var src = row[1]
                .Replace("\\n", "\n", StringComparison.Ordinal)
                .Replace("\\t", "\t", StringComparison.Ordinal)
                .Replace("\\u0001", "\u0001", StringComparison.Ordinal)
                .Replace("\\ufeff", "\uFEFF", StringComparison.Ordinal);
            var got = XmlRootExtractor.TryExtract(Encoding.UTF8.GetBytes(src), out var root)
                ? "{" + root.NamespaceUri + "}" + root.LocalName
                : "NULL";
            if (got != row[0])
            {
                mismatches.Add($"TryExtract({row[1]}) = {got}，Xerces 为 {row[0]}");
            }
        }
        AssertNoMismatch(mismatches, "XML 根元素");
    }

    /// <summary>固定几条调用方关心的 Tika 行为（它们同样出现在 detect_cases.tsv 里，这里写明意图）。</summary>
    [Fact]
    public void KnownTikaBehaviors()
    {
        var svg = Encoding.ASCII.GetBytes("<svg xmlns=\"http://www.w3.org/2000/svg\"/>");
        var padded = Encoding.ASCII.GetBytes("\n  ").Concat(svg).ToArray();
        var cases = new (string Name, byte[] Data, string? File, string Want)[]
        {
            ("空内容按文件名", [], "a.png", "image/png"),
            ("空内容没有文件名", [], null, FileTypeUtils.OctetStream),
            ("内容是 SVG 文件名是 png，仍是 svg 的 magic", svg, "a.png", "image/svg+xml"),
            ("开头有空白的 SVG 不被识别为 svg", padded, null, "text/plain"),
            ("路径取最后一段", [], "dir/sub/a.png", "image/png"),
            ("文件名线索只能细分已识别的类型：text/plain 不会变成 image/png", "hello"u8.ToArray(), "a.png", "text/plain"),
            ("text/plain 可以细分为 text/csv", "hello"u8.ToArray(), "a.csv", "text/csv"),
            ("# 之前才是 path，扩展名在 fragment 里就丢失", [], "a#b.png", FileTypeUtils.OctetStream),
            ("fragment 之前的 path 才是文件名", [], "a.png#x.txt", "image/png"),
            ("? 之后的 query 被丢弃", [], "a.png?x=.txt", "image/png"),
            ("含空格不是合法 URI，整串当文件名", [], "a b.png", "image/png"),
            ("%XX 按 UTF-8 解码后取最后一段", [], "a%2Fb.png", "image/png"),
            ("非法的 % 转义不是合法 URI，整串当文件名", [], "a%zz.png", "image/png"),
            ("scheme 不透明 URI 没有 path，文件名线索失效", [], "a:b.png", FileTypeUtils.OctetStream),
        };
        var mismatches = new List<string>();
        foreach (var (name, data, file, want) in cases)
        {
            var got = FileTypeUtils.GetMimeType(data, file);
            if (got != want)
            {
                mismatches.Add($"{name}: got {got} want {want}");
            }
        }
        AssertNoMismatch(mismatches, "已知行为");
    }

    [Fact]
    public void BlankNamesAreOctetStream()
    {
        Assert.Equal(FileTypeUtils.OctetStream, FileTypeUtils.GetMimeTypeByName("   \u3000"));
        Assert.Equal(FileTypeUtils.OctetStream, FileTypeUtils.GetMimeTypeByName(string.Empty));
        Assert.Equal(FileTypeUtils.OctetStream, FileTypeUtils.GetMimeTypeByName(null));
        // hutool 的空白还包含 U+FEFF、U+0000 等，但不含 U+00A0 以外的不间断空格之外的普通字符
        Assert.Equal(FileTypeUtils.OctetStream, FileTypeUtils.GetMimeTypeByName("\uFEFF\u0000\u200C"));
        Assert.Equal("image/png", FileTypeUtils.GetMimeTypeByName("a.png"));
    }

    [Fact]
    public void ExtensionAndPredicates()
    {
        Assert.Equal(".pdf", FileTypeUtils.GetExtension("application/pdf"));
        Assert.Equal(".png", FileTypeUtils.GetExtension("IMAGE/PNG"));
        Assert.Null(FileTypeUtils.GetExtension("not-a-mime-type"));
        Assert.Null(FileTypeUtils.GetExtension(null));
        Assert.True(FileTypeUtils.IsImage("image/png"));
        Assert.False(FileTypeUtils.IsImage("IMAGE/PNG"));
        Assert.False(FileTypeUtils.IsImage(null));
        Assert.True(FileTypeUtils.IsScriptable("image/svg+xml"));
        Assert.True(FileTypeUtils.IsScriptable("TEXT/HTML"));
        Assert.True(FileTypeUtils.IsScriptable("application/xhtml+xml"));
        Assert.False(FileTypeUtils.IsScriptable("application/vnd.openxmlformats-officedocument.wordprocessingml.document"));
        Assert.False(FileTypeUtils.IsScriptable(null));
        Assert.Equal(256 * 1024, FileTypeUtils.DetectLimit);
    }

    /// <summary>模型只解析一次且线程安全：并发调用不抛异常，结果与串行一致。</summary>
    [Fact]
    public void ConcurrentCallsAreConsistent()
    {
        var corpus = FileTypeTestData.LoadCorpus();
        var rows = FileTypeTestData.ReadTsv("detect_cases.tsv").Take(400).ToList();
        var expected = rows.Select(r => FileTypeUtils.GetMimeType(corpus[r[0]], FileTypeTestData.Unescape(r[1]))).ToArray();
        var failures = new System.Collections.Concurrent.ConcurrentBag<string>();
        Parallel.For(0, 32, worker =>
        {
            for (var round = 0; round < 3; round++)
            {
                for (var i = 0; i < rows.Count; i++)
                {
                    var index = (i + (worker * 13)) % rows.Count;
                    var got = FileTypeUtils.GetMimeType(corpus[rows[index][0]], FileTypeTestData.Unescape(rows[index][1]));
                    if (got != expected[index])
                    {
                        failures.Add($"{rows[index][0]}: {got} != {expected[index]}");
                    }
                }
                _ = FileTypeUtils.GetExtension("application/pdf");
                _ = FileTypeUtils.GetMimeTypeByName("a.png");
            }
        });
        Assert.Empty(failures);
        Assert.Same(MimeTypes.Default, MimeTypes.Default);
    }
}
