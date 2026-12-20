using System.IO.Compression;
using System.Text;

namespace Yudao.UnitTests.FileType;

/// <summary>
/// 文件类型识别用例表的读取工具。用例表由 Java 探针（JDK 17 + tika-core 3.3.1 + hutool-core）实跑生成，与 Go 版共用：
/// <list type="bullet">
/// <item>corpus.zip：合成的最小文件头语料（不含任何受版权保护的文件）</item>
/// <item>detect_cases.tsv：语料 id、文件名（转义写法，<c>\N</c> 表示 null）、期望类型，对应 <c>getMineType(byte[], String)</c></item>
/// <item>name_cases.tsv：仅文件名，对应 <c>getMineType(String)</c></item>
/// <item>ext_cases.tsv：类型串、期望扩展名（<c>\N</c> 为 Java 返回 null）、isImage、isScriptable</item>
/// <item>xml_root_cases.tsv：XmlRootExtractor 对小片段的根元素结果</item>
/// <item>magic_samples.tsv.gz：为每条 magic 合成的命中样本及变体</item>
/// <item>model.sha256：Java 探针 DumpModel 转储的 SHA-256</item>
/// </list>
/// </summary>
internal static class FileTypeTestData
{
    public static string PathOf(string name)
    {
        return Path.Combine(AppContext.BaseDirectory, "FileType", "testdata", name);
    }

    /// <summary>还原探针的转义：<c>\N</c> 为 null，<c>\\</c> 为反斜杠，<c>\uXXXX</c> 为 UTF-16 码元（孤立代理项原样保留，与 Java 一致）。</summary>
    public static string? Unescape(string s)
    {
        if (s == "\\N")
        {
            return null;
        }
        var sb = new StringBuilder(s.Length);
        for (var i = 0; i < s.Length;)
        {
            if (s[i] != '\\')
            {
                sb.Append(s[i]);
                i++;
                continue;
            }
            switch (s[i + 1])
            {
                case '\\':
                    sb.Append('\\');
                    i += 2;
                    break;
                case 'u':
                    sb.Append((char)Convert.ToInt32(s.Substring(i + 2, 4), 16));
                    i += 6;
                    break;
                default:
                    throw new FormatException("非法转义: " + s);
            }
        }
        return sb.ToString();
    }

    public static List<string[]> ReadTsv(string name)
    {
        var raw = File.ReadAllText(PathOf(name), new UTF8Encoding(false));
        if (raw.EndsWith('\n'))
        {
            raw = raw[..^1];
        }
        return raw.Split('\n').Select(line => line.Split('\t')).ToList();
    }

    public static Dictionary<string, byte[]> LoadCorpus()
    {
        var files = new Dictionary<string, byte[]>(StringComparer.Ordinal);
        using var zip = ZipFile.OpenRead(PathOf("corpus.zip"));
        foreach (var entry in zip.Entries)
        {
            using var stream = entry.Open();
            using var buffer = new MemoryStream();
            stream.CopyTo(buffer);
            var id = entry.Name.EndsWith(".bin", StringComparison.Ordinal) ? entry.Name[..^4] : entry.Name;
            files[id] = buffer.ToArray();
        }
        return files;
    }

    /// <summary>读取 gzip 压缩的文本文件。</summary>
    public static string ReadGzipText(string name)
    {
        using var file = File.OpenRead(PathOf(name));
        using var gzip = new GZipStream(file, CompressionMode.Decompress);
        using var reader = new StreamReader(gzip, new UTF8Encoding(false));
        return reader.ReadToEnd();
    }
}
