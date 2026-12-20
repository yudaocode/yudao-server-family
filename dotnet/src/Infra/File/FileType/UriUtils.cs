using System.Text;

namespace Yudao.Module.Infra.File.FileType;

/// <summary>一次成功解析的 URI 结果。</summary>
internal readonly record struct UriResult(string? Scheme, string? Path);

/// <summary>
/// 移植 java.net.URI（JDK 17，RFC 2396 + RFC 2732 变体）的解析，只保留 Tika 用到的结果：
/// <c>MimeTypes.detect</c> 会先 <c>new URI(resourceName)</c>，成功时取 scheme 与解码后的 path 的最后一段作为文件名，
/// 失败（URISyntaxException）时直接用原字符串。因此「含空格、反斜杠、%、# 的名字」的行为与普通路径不同。
/// 输入按 UTF-16 码元处理，与 Java 一致。
/// </summary>
internal sealed class UriUtils
{
    private const string Mark = "-_.!~*'()";
    private const string Reserved = ";/?:@&=+$,[]";
    private const string DashDot = "-.";
    private const string PChar = ":@&=+$,";
    private const string UserInfo = ";:&=+$,";
    private const string RegName = "$,;:@&=+";
    private const string ServerOnly = ":@[]";

    private static readonly CharSet SetUric = new(Reserved + Mark);
    private static readonly CharSet SetPath = new(PChar + Mark + ";/");
    private static readonly CharSet SetRegName = new(RegName + Mark);
    private static readonly CharSet SetServer = new(UserInfo + Mark + DashDot + ServerOnly);

    // 带 ] 的 IPv6 字面量允许 % 作为 scope id 的分隔符
    private static readonly CharSet SetServerPercent = new(UserInfo + Mark + DashDot + ServerOnly + "%");

    private readonly string _in;

    private UriUtils(string input)
    {
        _in = input;
    }

    /// <summary>
    /// 对应 <c>new URI(s)</c>：成功返回 true，并给出 scheme（没有为 null）与已按 UTF-8 解码的 path（不透明 URI 没有 path，为 null）；
    /// URISyntaxException 的情形返回 false。
    /// </summary>
    public static bool TryParse(string s, out UriResult result)
    {
        var parser = new UriUtils(s);
        return parser.ParseUri(out result);
    }

    private static bool IsAsciiAlphaNum(char c)
    {
        return c is (>= '0' and <= '9') or (>= 'a' and <= 'z') or (>= 'A' and <= 'Z');
    }

    private static bool IsHexUnit(char c)
    {
        return char.IsAsciiHexDigit(c);
    }

    private bool At(int start, int end, char c)
    {
        return start < end && _in[start] == c;
    }

    /// <summary>对应 Parser.scanEscape：返回转义序列结束位置；<c>%</c> 后不是两位十六进制时 URI 非法。</summary>
    private bool ScanEscape(int start, int n, char first, out int next)
    {
        next = start;
        if (first == '%')
        {
            if (start + 3 <= n && IsHexUnit(_in[start + 1]) && IsHexUnit(_in[start + 2]))
            {
                next = start + 3;
                return true;
            }
            return false;
        }
        if (first > 128 && !StringUtils.IsSpaceChar(first) && !StringUtils.IsIsoControl(first))
        {
            next = start + 1;
        }
        return true;
    }

    /// <summary>
    /// 对应 Parser.scan(start, n, lowMask, highMask)：返回第一个不属于字符集的位置。
    /// 遇到非法转义（<c>%</c> 后没有两位十六进制）时返回 false。
    /// </summary>
    private bool ScanSet(int start, int n, CharSet set, out int stop)
    {
        var i = start;
        while (i < n)
        {
            var c = _in[i];
            if (set.Contains(c))
            {
                i++;
                continue;
            }
            if (!ScanEscape(i, n, c, out var q))
            {
                stop = i;
                return false;
            }
            if (q > i)
            {
                i = q;
                continue;
            }
            break;
        }
        stop = i;
        return true;
    }

    /// <summary>对应 Parser.checkChars：区间内全部字符属于字符集。</summary>
    private bool CheckChars(int start, int end, CharSet set)
    {
        return ScanSet(start, end, set, out var q) && q >= end;
    }

    /// <summary>对应 Parser.scan(start, end, stop)：扫到 stop 中任一字符或结尾。</summary>
    private int ScanStop(int start, int end, string stop)
    {
        var i = start;
        while (i < end)
        {
            var c = _in[i];
            if (c < 128 && stop.Contains(c, StringComparison.Ordinal))
            {
                break;
            }
            i++;
        }
        return i;
    }

    private bool ParseUri(out UriResult result)
    {
        string? scheme = null;
        string? path = null;
        result = default;
        var n = _in.Length;

        // scan(0, n, "/?#", ":")：先遇到 / ? # 返回 -1，遇到 : 停下
        var colon = 0;
        while (colon < n)
        {
            var c = _in[colon];
            if (c is '/' or '?' or '#')
            {
                colon = -1;
                break;
            }
            if (c == ':')
            {
                break;
            }
            colon++;
        }

        int pos;
        if (colon >= 0 && At(colon, n, ':'))
        {
            if (colon == 0)
            {
                return false;
            }
            var first = _in[0];
            if (!(first is (>= 'a' and <= 'z') or (>= 'A' and <= 'Z')))
            {
                return false;
            }
            for (var k = 1; k < colon; k++)
            {
                var c = _in[k];
                if (!IsAsciiAlphaNum(c) && c is not ('+' or '-' or '.'))
                {
                    return false;
                }
            }
            scheme = _in[..colon];
            pos = colon + 1;
            if (At(pos, n, '/'))
            {
                if (!ParseHierarchical(pos, n, out pos, out path))
                {
                    return false;
                }
            }
            else
            {
                // 不透明 URI：scheme-specific part 必须非空，且没有 path
                var q = ScanStop(pos, n, "#");
                if (q <= pos || !CheckChars(pos, q, SetUric))
                {
                    return false;
                }
                pos = q;
            }
        }
        else if (!ParseHierarchical(0, n, out pos, out path))
        {
            return false;
        }

        if (At(pos, n, '#'))
        {
            if (!CheckChars(pos + 1, n, SetUric))
            {
                return false;
            }
            pos = n;
        }
        if (pos < n)
        {
            return false;
        }
        result = new UriResult(scheme, path);
        return true;
    }

    /// <summary>对应 Parser.parseHierarchical：<c>[//authority]path[?query]</c>。</summary>
    private bool ParseHierarchical(int start, int n, out int pos, out string? path)
    {
        pos = start;
        path = null;
        if (At(pos, n, '/') && At(pos + 1, n, '/'))
        {
            pos += 2;
            var q = ScanStop(pos, n, "/?#");
            if (q > pos)
            {
                if (!ParseAuthority(pos, q))
                {
                    return false;
                }
                pos = q;
            }
            else if (q >= n)
            {
                // 空 authority 只允许后跟非空 path、query 或 fragment
                return false;
            }
        }
        var end = ScanStop(pos, n, "?#");
        if (!CheckChars(pos, end, SetPath))
        {
            return false;
        }
        path = DecodePath(_in[pos..end]);
        pos = end;
        if (At(pos, n, '?'))
        {
            pos++;
            end = ScanStop(pos, n, "#");
            if (!CheckChars(pos, end, SetUric))
            {
                return false;
            }
            pos = end;
        }
        return true;
    }

    /// <summary>
    /// 对应 Parser.parseAuthority：authority 既可以是 server 也可以是 registry 形式，
    /// 只要字符合法且（含 <c>[</c> 时）IPv6 字面量正确即可。
    /// </summary>
    private bool ParseAuthority(int start, int n)
    {
        var serverSet = SetServer;
        for (var i = start; i < n; i++)
        {
            if (_in[i] == ']')
            {
                serverSet = SetServerPercent;
                break;
            }
        }
        var serverChars = ScanSet(start, n, serverSet, out var q) && q == n;
        var regChars = ScanSet(start, n, SetRegName, out q) && q == n;
        if (regChars)
        {
            return true;
        }
        if (!serverChars)
        {
            return false;
        }
        return ValidBracketServer(_in[start..n]);
    }

    /// <summary>校验含 IPv6 字面量的 server 形式：<c>[userinfo@][ipv6][:port]</c>。</summary>
    private static bool ValidBracketServer(string auth)
    {
        var at = auth.LastIndexOf('@');
        if (at >= 0)
        {
            auth = auth[(at + 1)..];
        }
        if (!auth.StartsWith('['))
        {
            return false;
        }
        var end = auth.IndexOf(']', StringComparison.Ordinal);
        if (end < 2)
        {
            return false;
        }
        var host = auth[1..end];
        var pct = host.IndexOf('%', StringComparison.Ordinal);
        if (pct >= 0)
        {
            if (pct + 1 == host.Length)
            {
                return false;
            }
            host = host[..pct];
        }
        if (!Ipv6Address.IsValid(host))
        {
            return false;
        }
        var rest = auth[(end + 1)..];
        if (rest.Length == 0)
        {
            return true;
        }
        if (rest[0] != ':')
        {
            return false;
        }
        for (var i = 1; i < rest.Length; i++)
        {
            if (rest[i] is < '0' or > '9')
            {
                return false;
            }
        }
        return true;
    }

    /// <summary>对应 URI.decode：把 %XX 按 UTF-8 解码，非法序列换成 U+FFFD。</summary>
    private static string DecodePath(string s)
    {
        if (!s.Contains('%', StringComparison.Ordinal))
        {
            return s;
        }
        var sb = new StringBuilder(s.Length);
        var i = 0;
        while (i < s.Length)
        {
            if (s[i] != '%')
            {
                sb.Append(s[i]);
                i++;
                continue;
            }
            var raw = new List<byte>();
            while (i + 2 < s.Length && s[i] == '%')
            {
                raw.Add((byte)((HexValue(s[i + 1]) << 4) | HexValue(s[i + 2])));
                i += 3;
            }
            if (raw.Count == 0)
            {
                sb.Append('%');
                i++;
                continue;
            }
            sb.Append(DecodeUtf8Lossy(raw.ToArray()));
        }
        return sb.ToString();
    }

    /// <summary>按 UTF-8 解码，每个无法解码的字节换成一个 U+FFFD。</summary>
    private static string DecodeUtf8Lossy(byte[] raw)
    {
        var sb = new StringBuilder();
        var rest = raw.AsSpan();
        while (!rest.IsEmpty)
        {
            var status = Rune.DecodeFromUtf8(rest, out var rune, out var consumed);
            if (status == System.Buffers.OperationStatus.Done)
            {
                sb.Append(rune.ToString());
                rest = rest[consumed..];
            }
            else
            {
                sb.Append('\uFFFD');
                rest = rest[1..];
            }
        }
        return sb.ToString();
    }

    private static int HexValue(char c)
    {
        return c switch
        {
            >= '0' and <= '9' => c - '0',
            >= 'a' and <= 'f' => c - 'a' + 10,
            _ => c - 'A' + 10,
        };
    }

    /// <summary>字符集：ASCII 字母数字加一组额外字符；允许 <c>%XX</c> 转义与非 ASCII 的「other」字符（见 ScanEscape）。</summary>
    private sealed class CharSet
    {
        private readonly string _chars;

        public CharSet(string chars)
        {
            _chars = chars;
        }

        public bool Contains(char c)
        {
            return c < 128 && (IsAsciiAlphaNum(c) || _chars.Contains(c, StringComparison.Ordinal));
        }
    }
}

/// <summary>IPv6 字面量校验，按 Go net/netip.ParseAddr 的规则（不含 zone）：最多 8 组、至多一个 <c>::</c>、尾部可以是点分十进制 IPv4。</summary>
internal static class Ipv6Address
{
    public static bool IsValid(string s)
    {
        var i = 0;
        var ellipsis = -1;
        if (s.Length >= 2 && s[0] == ':' && s[1] == ':')
        {
            ellipsis = 0;
            i = 2;
            if (s.Length == 2)
            {
                return true;
            }
        }
        var groups = 0;
        while (i < s.Length)
        {
            var start = i;
            var digits = 0;
            while (i < s.Length && char.IsAsciiHexDigit(s[i]))
            {
                digits++;
                i++;
            }
            if (digits == 0)
            {
                return false;
            }
            if (i < s.Length && s[i] == '.')
            {
                // 尾部的 IPv4 占两组
                if ((ellipsis < 0 && groups != 6) || (ellipsis >= 0 && groups > 6))
                {
                    return false;
                }
                if (!IsValidIpv4(s[start..]))
                {
                    return false;
                }
                groups += 2;
                i = s.Length;
                break;
            }
            if (digits > 4)
            {
                return false;
            }
            groups++;
            if (groups > 8)
            {
                return false;
            }
            if (i == s.Length)
            {
                break;
            }
            if (s[i] != ':')
            {
                return false;
            }
            i++;
            if (i == s.Length)
            {
                return false;
            }
            if (s[i] == ':')
            {
                if (ellipsis >= 0)
                {
                    return false;
                }
                ellipsis = groups;
                i++;
                if (i == s.Length)
                {
                    break;
                }
            }
        }
        if (ellipsis < 0)
        {
            return groups == 8;
        }
        // :: 至少替代一个全 0 组
        return groups < 8;
    }

    private static bool IsValidIpv4(string s)
    {
        var parts = s.Split('.');
        if (parts.Length != 4)
        {
            return false;
        }
        foreach (var part in parts)
        {
            if (part.Length is 0 or > 3 || (part.Length > 1 && part[0] == '0'))
            {
                return false;
            }
            var v = 0;
            foreach (var c in part)
            {
                if (c is < '0' or > '9')
                {
                    return false;
                }
                v = (v * 10) + (c - '0');
            }
            if (v > 255)
            {
                return false;
            }
        }
        return true;
    }
}
