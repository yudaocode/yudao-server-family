using System.Text;
using Yudao.Framework.Common.Exceptions;
using Yudao.Module.Infra.Enums;

namespace Yudao.Module.Infra.File;

/// <summary>
/// 文件路径与 URL 的工具函数：FilePathUtils、hutool FileUtil#getName / #extName、HttpUtils 的路径编码与解码、FileTypeUtils 的
/// Content-Disposition。用例与 Go <c>internal/infra/file</c> 相同，来自 Java 探针实跑（<c>tests/UnitTests/File/testdata/java_probe.jsonl</c>）。
/// </summary>
internal static class FilePaths
{
    private const string UpperHex = "0123456789ABCDEF";

    /// <summary>hutool FileNameUtil.SPECIAL_SUFFIX：按两段取的扩展名。</summary>
    private static readonly string[] SpecialSuffixes = ["tar.bz2", "tar.Z", "tar.gz", "tar.xz"];

    /// <summary>
    /// FilePathUtils#validateFileName：空串（与 null）原样通过；否则必须是合法路径、不含 <c>/</c>，且等于 hutool FileUtil.getName(name)。
    /// </summary>
    public static void ValidateFileName(string? name)
    {
        if (string.IsNullOrEmpty(name))
        {
            return;
        }
        if (!IsPathValid(name) || name.Contains('/', StringComparison.Ordinal) || name != GetName(name))
        {
            throw ServiceException.Of(ErrorCodeConstants.FilePathInvalid);
        }
    }

    /// <summary>FilePathUtils#isDirectoryValid：空串（与 null）或合法路径。</summary>
    public static bool IsDirectoryValid(string? directory) => string.IsNullOrEmpty(directory) || IsPathValid(directory);

    /// <summary>FilePathUtils#validatePath：空串或不合法时报「文件路径不正确」。</summary>
    public static void ValidatePath(string? path)
    {
        if (string.IsNullOrEmpty(path) || !IsPathValid(path))
        {
            throw ServiceException.Of(ErrorCodeConstants.FilePathInvalid);
        }
    }

    /// <summary>
    /// FilePathUtils#isPathValid：只接受安全的相对路径。不能以 <c>/</c>、<c>\</c> 开头，不能含 <c>\</c> 或 NUL，不能是盘符开头（第一个
    /// UTF-16 字符是字母且第二个是 <c>:</c>），按 <c>/</c> 切分后不能有空段、<c>.</c>、<c>..</c>。Java 另用 Paths.get(path).isAbsolute()
    /// 兜底，Unix 上只有 <c>/</c> 开头才是绝对路径、只有 NUL 抛 InvalidPathException，都已在前面排除。
    /// </summary>
    public static bool IsPathValid(string path)
    {
        if (path.StartsWith('/') || path.StartsWith('\\'))
        {
            return false;
        }
        if (path.Contains('\\', StringComparison.Ordinal) || path.Contains('\0', StringComparison.Ordinal))
        {
            return false;
        }
        if (path.Length >= 2 && char.IsLetter(path[0]) && path[1] == ':')
        {
            return false;
        }
        foreach (var segment in path.Split('/'))
        {
            if (segment.Length == 0 || segment == "." || segment == "..")
            {
                return false;
            }
        }
        return true;
    }

    /// <summary>hutool FileUtil.getName：去掉结尾的一个 <c>/</c> 或 <c>\</c> 后，取最后一个分隔符之后的部分。</summary>
    public static string GetName(string path)
    {
        var end = path.Length;
        if (end == 0)
        {
            return path;
        }
        if (path[end - 1] is '/' or '\\')
        {
            end--;
        }
        var begin = 0;
        for (var i = end - 1; i >= 0; i--)
        {
            if (path[i] is '/' or '\\')
            {
                begin = i + 1;
                break;
            }
        }
        return path[begin..end];
    }

    /// <summary>
    /// hutool FileUtil.extName：最后一个 <c>.</c> 之后的部分；倒数两段含 tar.gz 等时取两段（含前一个点之后的全部）；扩展名里有
    /// <c>/</c>、<c>\</c> 时为空串。
    /// </summary>
    public static string ExtName(string? name)
    {
        if (name is null)
        {
            return "";
        }
        var index = name.LastIndexOf('.');
        if (index < 0)
        {
            return "";
        }
        var second = index == 0 ? -1 : name.LastIndexOf('.', index - 1);
        var start = second >= 0 ? second + 1 : index;
        var candidate = name[start..];
        if (SpecialSuffixes.Any(suffix => candidate.Contains(suffix, StringComparison.Ordinal)))
        {
            return candidate;
        }
        var ext = name[(index + 1)..];
        return ext.Contains('/', StringComparison.Ordinal) || ext.Contains('\\', StringComparison.Ordinal) ? "" : ext;
    }

    /// <summary>
    /// Spring UriUtils#encodePathSegment（UTF-8）：路径段允许的字符（RFC 3986 pchar：字母数字、<c>-._~</c>、<c>!$&amp;'()*+,;=</c>、
    /// <c>:</c>、<c>@</c>）原样保留，其余按 UTF-8 字节写成大写的 %XX。落单的代理项按 Java String#getBytes 写成 <c>?</c>。
    /// </summary>
    public static string EncodeUrlPathSegment(string segment)
    {
        var builder = new StringBuilder(segment.Length);
        foreach (var b in JavaUtf8(segment))
        {
            if (IsPathSegmentChar(b))
            {
                builder.Append((char)b);
                continue;
            }
            builder.Append('%').Append(UpperHex[b >> 4]).Append(UpperHex[b & 0xF]);
        }
        return builder.ToString();
    }

    private static bool IsPathSegmentChar(byte b) =>
        b is >= (byte)'a' and <= (byte)'z' or >= (byte)'A' and <= (byte)'Z' or >= (byte)'0' and <= (byte)'9'
        || "-._~!$&'()*+,;=:@".Contains((char)b, StringComparison.Ordinal);

    /// <summary>Java String#getBytes(UTF_8)：落单的代理项写成 <c>?</c>（.NET 的编码器写成 U+FFFD）。</summary>
    private static byte[] JavaUtf8(string text)
    {
        var builder = new StringBuilder(text.Length);
        for (var i = 0; i < text.Length; i++)
        {
            var c = text[i];
            if (char.IsHighSurrogate(c) && i + 1 < text.Length && char.IsLowSurrogate(text[i + 1]))
            {
                builder.Append(c).Append(text[i + 1]);
                i++;
            }
            else
            {
                builder.Append(char.IsSurrogate(c) ? '?' : c);
            }
        }
        return Encoding.UTF8.GetBytes(builder.ToString());
    }

    /// <summary>HttpUtils#encodeUrlPath：按 <c>/</c> 切段（保留空段），逐段编码后再用 <c>/</c> 拼回。</summary>
    public static string EncodeUrlPath(string path) =>
        path.Length == 0 ? path : string.Join('/', path.Split('/').Select(EncodeUrlPathSegment));

    /// <summary>
    /// HttpUtils#decodeUrlPath：<c>+</c> 保持字面（先换成 %2B），其余按 java.net.URLDecoder（UTF-8）解码。<c>%</c> 之后不足两个字符或不是
    /// 十六进制时报错（Java IllegalArgumentException，按系统异常）；连续的 %XX 合成字节后按 UTF-8 解码，非法序列换成 U+FFFD。
    /// </summary>
    public static string DecodeUrlPath(string path)
    {
        if (path.Length == 0)
        {
            return path;
        }
        var builder = new StringBuilder(path.Length);
        for (var i = 0; i < path.Length;)
        {
            if (path[i] != '%')
            {
                builder.Append(path[i]);
                i++;
                continue;
            }
            var bytes = new List<byte>();
            while (i + 2 < path.Length && path[i] == '%')
            {
                var high = HexValue(path[i + 1]);
                var low = HexValue(path[i + 2]);
                if (high < 0 || low < 0)
                {
                    throw new ArgumentException("URLDecoder: Illegal hex characters in escape (%) pattern");
                }
                bytes.Add((byte)(high << 4 | low));
                i += 3;
            }
            if (i < path.Length && path[i] == '%')
            {
                throw new ArgumentException("URLDecoder: Incomplete trailing escape (%) pattern");
            }
            builder.Append(Encoding.UTF8.GetString([.. bytes]));
        }
        return builder.ToString();
    }

    private static int HexValue(char c) => c switch
    {
        >= '0' and <= '9' => c - '0',
        >= 'a' and <= 'f' => c - 'a' + 10,
        >= 'A' and <= 'F' => c - 'A' + 10,
        _ => -1,
    };

    /// <summary>
    /// HttpUtils#removeUrlQuery：不含 <c>?</c> 时原样返回；否则按 hutool UrlBuilder 重新拼出 <c>协议://主机[:端口]路径</c>：协议转小写，
    /// 用户信息、查询串与片段去掉，路径逐段先解码（<c>+</c> 保持字面）再按路径段编码。没有协议的相对地址 Java 退回
    /// <c>new File(url).toURI()</c>（拼上进程的工作目录），这里同样拼工作目录后按 file 协议输出。含控制字符的地址按系统异常，
    /// 异常文案固定、不带原地址（可能带预签名查询串或用户信息）。
    /// </summary>
    public static string RemoveUrlQuery(string raw)
    {
        if (!raw.Contains('?', StringComparison.Ordinal))
        {
            return raw;
        }
        var url = raw.Trim();
        if (url.Any(c => c < 0x20 || c == 0x7F))
        {
            throw SafeMessage.Mark(new FormatException("文件 URL 无法解析"));
        }
        var hash = url.IndexOf('#', StringComparison.Ordinal);
        if (hash >= 0)
        {
            url = url[..hash];
        }
        var (scheme, rest) = SplitScheme(url);
        if (scheme is null)
        {
            return "file:" + RebuildPath(Path.GetFullPath(Path.Combine(Directory.GetCurrentDirectory(), raw)).Replace('\\', '/'));
        }
        var question = rest.IndexOf('?', StringComparison.Ordinal);
        if (question >= 0)
        {
            rest = rest[..question];
        }
        var builder = new StringBuilder(scheme.ToLowerInvariant()).Append(':');
        if (!rest.StartsWith('/'))
        {
            // 不透明的地址（如 mailto:a@b.com）：路径为 /{opaque}
            return builder.Append(RebuildPath("/" + rest)).ToString();
        }
        var path = rest;
        var host = "";
        if (rest.StartsWith("//", StringComparison.Ordinal))
        {
            var authorityEnd = rest.IndexOf('/', 2);
            var authority = authorityEnd < 0 ? rest[2..] : rest[2..authorityEnd];
            path = authorityEnd < 0 ? "" : rest[authorityEnd..];
            var at = authority.LastIndexOf('@');
            host = at >= 0 ? authority[(at + 1)..] : authority;
            if (!ValidHostPort(host))
            {
                throw SafeMessage.Mark(new FormatException("文件 URL 无法解析"));
            }
        }
        return builder.Append("//").Append(host).Append(RebuildPath(path)).ToString();
    }

    /// <summary>
    /// 主机与端口的检查（同 java.net.URLStreamHandler#parseURL 的规则）：<c>[</c> 开头时须有 <c>]</c> 且其中是 IPv6 字面量，之后只能是
    /// <c>:端口</c>；端口只能是数字（可为空）。不合法时按系统异常、文案不带原地址（家族规则，同 Go removeURLQuery 与公共 E2E
    /// test_infra_apilog.test_unparsable_file_url_error_hides_url；hutool URLUtil#url 在 MalformedURLException 后会改按文件路径解析）。
    /// </summary>
    private static bool ValidHostPort(string host)
    {
        string port;
        if (host.StartsWith('['))
        {
            var close = host.IndexOf(']', StringComparison.Ordinal);
            if (close <= 2 || !global::System.Net.IPAddress.TryParse(host[1..close], out var address)
                || address.AddressFamily != global::System.Net.Sockets.AddressFamily.InterNetworkV6)
            {
                return false;
            }
            var after = host[(close + 1)..];
            if (after.Length == 0)
            {
                return true;
            }
            if (after[0] != ':')
            {
                return false;
            }
            port = after[1..];
        }
        else
        {
            var colon = host.IndexOf(':', StringComparison.Ordinal);
            port = colon < 0 ? "" : host[(colon + 1)..];
        }
        return port.All(char.IsAsciiDigit);
    }

    /// <summary>
    /// HttpUtils#removeUrlPathQueryAndFragment：从第一个 <c>?</c>，或在它之前出现的第一个 <c>#</c> 处截断（空串原样返回）。
    /// </summary>
    public static string RemoveUrlPathQueryAndFragment(string path)
    {
        var end = path.Length;
        var query = path.IndexOf('?', StringComparison.Ordinal);
        if (query >= 0)
        {
            end = query;
        }
        var fragment = path.IndexOf('#', StringComparison.Ordinal);
        if (fragment >= 0 && fragment < end)
        {
            end = fragment;
        }
        return path[..end];
    }

    /// <summary>RFC 3986 的协议：ASCII 字母开头，其后字母、数字、<c>+</c>、<c>-</c>、<c>.</c>，以 <c>:</c> 结束；没有时为 null。</summary>
    private static (string? Scheme, string Remainder) SplitScheme(string url)
    {
        for (var i = 0; i < url.Length; i++)
        {
            var c = url[i];
            if (char.IsAsciiLetter(c))
            {
                continue;
            }
            if (char.IsAsciiDigit(c) || c is '+' or '-' or '.')
            {
                if (i == 0)
                {
                    return (null, url);
                }
                continue;
            }
            if (c == ':' && i > 0)
            {
                return (url[..i], url[(i + 1)..]);
            }
            if (c == ':')
            {
                throw SafeMessage.Mark(new FormatException("文件 URL 无法解析"));
            }
            return (null, url);
        }
        return (null, url);
    }

    /// <summary>hutool UrlPath：按 <c>/</c> 切段（保留空段与结尾的 <c>/</c>），每段解码后按路径段编码。解码失败的段原样保留。</summary>
    internal static string RebuildPath(string path) => string.Join('/', path.Split('/').Select(segment =>
    {
        try
        {
            return EncodeUrlPathSegment(DecodeUrlPath(segment));
        }
        catch (ArgumentException)
        {
            return segment;
        }
    }));

    /// <summary>
    /// FileTypeUtils#buildContentDisposition：<c>类型;filename="退化文件名";filename*=UTF-8''编码文件名</c>（分号后没有空格）。
    /// </summary>
    public static string ContentDisposition(string dispositionType, string filename) =>
        dispositionType + ";filename=\"" + FallbackFilename(filename) + "\";filename*=UTF-8''" + EncodeUrlPathSegment(filename);

    /// <summary>
    /// FileTypeUtils#buildFallbackFilename：空时为 download；逐个 UTF-16 字符处理，<c>"</c> 与 <c>\</c> 前加 <c>\</c>，可打印 ASCII
    /// 原样，其余换成 <c>_</c>（增补平面字符是两个 <c>_</c>）。
    /// </summary>
    public static string FallbackFilename(string filename)
    {
        if (filename.Length == 0)
        {
            return "download";
        }
        var builder = new StringBuilder(filename.Length);
        foreach (var c in filename)
        {
            if (c is '"' or '\\')
            {
                builder.Append('\\').Append(c);
            }
            else if (c is >= ' ' and <= '~')
            {
                builder.Append(c);
            }
            else
            {
                builder.Append('_');
            }
        }
        return builder.ToString();
    }
}
