using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using Xunit;
using Yudao.Module.Infra.File.FileType;

namespace Yudao.UnitTests.FileType;

/// <summary>
/// 解析 tika-mimetypes.xml 后的内部模型（magic 排序、root-XML、文件名模式、类型表）与 Java 探针 DumpModel 转储的逐行指纹比对，
/// 以及内嵌 XML 与 tika-core 3.3.1 jar 里原文一致。
/// </summary>
public class MimeTypesModelTests
{
    // Go 版目录里那份 tika-mimetypes.xml（原样取自 tika-core-3.3.1.jar）的 SHA-256
    private const string EmbeddedXmlSha256 = "b213c35123f215e11a9fa12d7907c9bb0a5b79214a89eeaf343984ba69143e6d";

    /// <summary>对应探针 DumpModel.esc：反斜杠与非可打印 ASCII 转成 \uXXXX。</summary>
    private static string Escape(string s)
    {
        var sb = new StringBuilder();
        foreach (var c in s)
        {
            if (c == '\\')
            {
                sb.Append("\\\\");
            }
            else if (c is < (char)0x20 or > (char)0x7E)
            {
                sb.Append(CultureInfo.InvariantCulture, $"\\u{(int)c:x4}");
            }
            else
            {
                sb.Append(c);
            }
        }
        return sb.ToString();
    }

    private static List<string> SortedKeys<T>(IEnumerable<KeyValuePair<string, T>> map)
    {
        var keys = map.Select(kv => kv.Key).ToList();
        keys.Sort(StringComparer.Ordinal);
        return keys;
    }

    /// <summary>生成与 Java 探针 DumpModel 同格式的内部模型转储。</summary>
    private static string BuildModelDump(MimeTypes m)
    {
        var inv = CultureInfo.InvariantCulture;
        var sb = new StringBuilder();
        for (var i = 0; i < m.Magics.Count; i++)
        {
            var mg = m.Magics[i];
            sb.Append(inv, $"M\t{i}\t{mg.Priority}\t{mg.Size}\t{mg.Type.Name}\t{Escape(mg.Text)}\n");
        }
        for (var i = 0; i < m.Xmls.Count; i++)
        {
            var x = m.Xmls[i];
            foreach (var r in x.RootXmls)
            {
                var ns = r.NamespaceUri.Length == 0 ? "null" : r.NamespaceUri;
                var local = r.LocalName.Length == 0 ? "null" : r.LocalName;
                sb.Append(inv, $"X\t{i}\t{x.Name}\t{Escape(ns)}\t{Escape(local)}\n");
            }
        }
        foreach (var k in SortedKeys(m.Patterns.Names))
        {
            sb.Append(inv, $"N\t{Escape(k)}\t{m.Patterns.Names[k].Name}\n");
        }
        foreach (var k in SortedKeys(m.Patterns.Extensions))
        {
            sb.Append(inv, $"E\t{Escape(k)}\t{m.Patterns.Extensions[k].Name}\n");
        }
        foreach (var g in m.Patterns.SortedGlobs)
        {
            sb.Append(inv, $"G\t{Escape(g.Key)}\t{g.Type.Name}\n");
        }
        sb.Append(inv, $"L\t{m.Patterns.MinExtensionLength}\t{m.Patterns.MaxExtensionLength}\n");
        foreach (var k in SortedKeys(m.Types))
        {
            var mt = m.Types[k];
            var sup = m.Registry.GetSupertype(mt.Type);
            var aliases = m.Registry.Registry
                .Where(kv => kv.Value.EqualsType(mt.Type) && kv.Key != mt.Type.ToString())
                .Select(kv => kv.Key)
                .ToList();
            aliases.Sort(StringComparer.Ordinal);
            sb.Append(inv, $"T\t{k}\t{mt.Name}\t{(mt.Interpreted ? "true" : "false")}\t{string.Join(',', mt.Extensions)}\t{sup?.ToString() ?? "null"}\t{string.Join(',', aliases)}\n");
        }
        return sb.ToString();
    }

    /// <summary>
    /// 内部模型转储的 SHA-256 与 Java 一致。转储全文约 300KB，不入库，只保存指纹；设置环境变量 TIKA_MODEL_DUMP
    /// 可导出 .NET 侧全文，与 Java 探针的 model-java.tsv 用 diff 对照。
    /// </summary>
    [Fact]
    public void ModelDumpMatchesJava()
    {
        var dump = BuildModelDump(MimeTypes.Default);
        var path = Environment.GetEnvironmentVariable("TIKA_MODEL_DUMP");
        if (!string.IsNullOrEmpty(path))
        {
            File.WriteAllText(path, dump, new UTF8Encoding(false));
        }
        var want = File.ReadAllText(FileTypeTestData.PathOf("model.sha256")).Trim();
        var got = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(dump)));
        Assert.Equal(want, got);
    }

    [Fact]
    public void EmbeddedXmlIsTikaCore331Original()
    {
        using var stream = typeof(MimeTypes).Assembly.GetManifestResourceStream("Yudao.Module.Infra.File.FileType.tika-mimetypes.xml");
        Assert.NotNull(stream);
        var hash = Convert.ToHexStringLower(SHA256.HashData(stream));
        Assert.Equal(EmbeddedXmlSha256, hash);
    }
}
