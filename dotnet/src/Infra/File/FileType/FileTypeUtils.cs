namespace Yudao.Module.Infra.File.FileType;

/// <summary>
/// 按内容和文件名识别文件类型，对应 Java 的 <c>FileTypeUtils</c>（底层是 Apache Tika 3.3.1 的 tika-core）。
/// <para>
/// Tika 的 Java 侧只有 tika-core（没有 tika-parsers，也没有额外的 Detector 服务），<c>new Tika()</c> 的 DefaultDetector
/// 退化为 MimeTypes：先按 magic 字节和 XML 根元素识别，再把文件名当线索细分。本命名空间用 BCL 移植了这条路径，
/// 并内嵌 tika-core 里同一份 tika-mimetypes.xml（见同目录 NOTICE，嵌入资源名 <c>Yudao.Module.Infra.File.FileType.tika-mimetypes.xml</c>）。
/// 内部模型的命名与 Tika 一一对应：MimeTypes、MimeType、MediaType、MediaTypeRegistry、Magic、MagicMatch、AndClause、OrClause、
/// MinShouldMatchClause、MagicDetector、Patterns、TextDetector、XmlRootExtractor、UriUtils（java.net.URI）。
/// </para>
/// <para>
/// 与 Java 的对照结果由单测 testdata 下的用例表保证，用例表由 Java 探针（JDK 17 + tika-core 3.3.1 + hutool-core）实跑生成，
/// 与 Go 版（go/internal/infra/file/filetype）共用。
/// </para>
/// <para>
/// 已知局限（都只影响畸形输入，用例表里没有差异；与 Go 版相同）：
/// </para>
/// <list type="bullet">
/// <item>XML 根元素由手写的序言解析器提取（<see cref="XmlRootExtractor"/>），近似 JDK 内置 Xerces 的致命错误与分块读取行为：
/// UCS-4 与 EBCDIC 起始的文档一律视为取不到根元素；GBK、Big5、Shift_JIS、EUC 声明的文档只按「前导字节加尾字节为一个汉字」近似解码；
/// XML 1.0 的名字字符表取自 JDK 的 XMLChar，XML 1.1 取第 5 版区间。</item>
/// <item>非法 UTF-8 的惰性解码阈值（前 4 个字符内的非法字节立即失败，其后推进到才失败）由探针标定，未还原 Xerces 的缓冲细节；
/// Go 版的差分模糊测试对数十万条随机 XML 文档有 2 例不一致：根元素之后紧跟非法字节且文档带 DOCTYPE 内部实体，以及 XML 1.1 加内部实体引用。
/// 这里没有重跑模糊测试，同一套算法预期有同样的 2 类差异。</item>
/// <item>序言解析器只记录内部子集里的实体以判断语法，不展开实体、不应用 ATTLIST 默认属性。合法 UTF-8 的普通 SVG 与 Java 实测一致：
/// 字面 xmlns 为 image/svg+xml；ATTLIST 默认 xmlns、内部实体提供 xmlns、只带 <c>&lt;!DOCTYPE svg&gt;</c> 的字面 xmlns 两侧都是 text/plain。
/// 其它 DTD 写法未逐一实跑。</item>
/// <item>正则在 .NET 里直接用 Java 正则（<see cref="RegexUtils"/> 只抹平 <c>\s \d \w .</c> 的差异），反向引用与环视由 .NET 原生支持，
/// 不像 Go 版需要为 x-ms-owner、x-dbf 手写等价实现；换成新的 tika-mimetypes.xml 时需要重新核对（模型转储单测会报警）。</item>
/// <item>大小写转换、空白字符判定用 .NET 的 Unicode 表，与 Java 17 的 Unicode 版本不同时，仅在极少数新增字符上有差异。</item>
/// <item>Java 的 <c>MimeTypes.forName</c> 会把未知类型登记进全局表，<see cref="GetExtension"/> 不做这件事（不影响任何识别结果）。</item>
/// </list>
/// </summary>
internal static class FileTypeUtils
{
    /// <summary>无法识别时的兜底类型，对应 <c>MimeTypes.OCTET_STREAM</c>。</summary>
    public const string OctetStream = "application/octet-stream";

    /// <summary>对应 <c>FileTypeUtils.DETECT_LIMIT</c>：通过流探测类型时最多读取的头部字节数。</summary>
    public const int DetectLimit = 256 * 1024;

    /// <summary>
    /// 对应 <c>FileTypeUtils#getMineType(byte[] data, String name)</c>：先按内容识别，name 非 null 时再把文件名当线索细分。
    /// name 为 null 等价于 Java 的 <c>tika.detect(data)</c>，否则是 <c>tika.detect(data, name)</c>；name 不是纯文件名而是路径、
    /// URL 或带 <c>#</c> <c>?</c> <c>%</c> 的字符串时，按 java.net.URI 的规则解析后取最后一段。
    /// 内部出错（Java 里捕获 Exception 与 LinkageError 的分支）时退回只按文件名识别，见 <see cref="GetMimeTypeByName"/>。
    /// 无法识别返回 <see cref="OctetStream"/>。
    /// </summary>
    public static string GetMimeType(ReadOnlySpan<byte> data, string? name)
    {
#pragma warning disable CA1031 // 与 Java detectContent 的 catch (Exception | LinkageError) 一致：识别失败一律退回按文件名识别
        try
        {
            return MimeTypes.Default.Detect(data, name).ToString();
        }
        catch (Exception ex) when (ex is not OutOfMemoryException)
        {
            return GetMimeTypeByName(name);
        }
#pragma warning restore CA1031
    }

    /// <summary>
    /// 对应 <c>FileTypeUtils#getMineType(String name)</c> 与 detectByName：只按文件名（扩展名、整名、glob）识别。
    /// 空白名字（hutool <c>StrUtil.isBlank</c>）返回 <see cref="OctetStream"/>；这里不做 URI 解析，名字原样参与匹配，先精确后小写。
    /// </summary>
    public static string GetMimeTypeByName(string? name)
    {
        if (StringUtils.IsBlank(name))
        {
            return OctetStream;
        }
#pragma warning disable CA1031 // 模型载入失败时无法按文件名识别，只能返回兜底类型
        try
        {
            return MimeTypes.Default.GetMimeTypeByName(name!).Name;
        }
        catch (Exception ex) when (ex is not OutOfMemoryException)
        {
            return OctetStream;
        }
#pragma warning restore CA1031
    }

    /// <summary>
    /// 对应 <c>FileTypeUtils#getExtension</c>：返回 mimeType 登记的第一个扩展名（含点，如 <c>.pdf</c>）。
    /// 类型未登记或没有扩展名时返回空串；格式非法（含 null）时返回 null（Java 记录警告并返回 null）。别名按规范类型查找，
    /// 大小写不敏感，带参数的类型（<c>text/plain; charset=utf-8</c>）因为不在登记表里返回空串。
    /// </summary>
    public static string? GetExtension(string? mimeType)
    {
        return MimeTypes.Default.ForName(mimeType)?.GetExtension();
    }

    /// <summary>对应 <c>FileTypeUtils#isImage</c>：以 <c>image/</c> 开头（区分大小写）。</summary>
    public static bool IsImage(string? mimeType)
    {
        return mimeType is not null && mimeType.StartsWith("image/", StringComparison.Ordinal);
    }

    /// <summary>
    /// 对应 <c>FileTypeUtils#isScriptable</c>：同源直接打开时可能执行脚本的类型，包含 svg 或 html（忽略大小写），
    /// 或以 xml 结尾（忽略大小写）。openxmlformats 的 document、sheet 等不属于此类。
    /// </summary>
    public static bool IsScriptable(string? mimeType)
    {
        if (mimeType is null)
        {
            return false;
        }
        // hutool containsAnyIgnoreCase 是先 toLowerCase 再比较；不用 OrdinalIgnoreCase，它按大写折叠，会让 U+017F（长 s）等于 s
        var lower = StringUtils.ToLowerEnglish(mimeType);
        return lower.Contains("svg", StringComparison.Ordinal) ||
            lower.Contains("html", StringComparison.Ordinal) ||
            lower.EndsWith("xml", StringComparison.Ordinal);
    }
}
