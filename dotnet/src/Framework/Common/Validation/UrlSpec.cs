using System.Net;
using System.Net.Sockets;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Common.Validation;

/// <summary>
/// 判断 <c>new java.net.URL(spec)</c> 是否成功（Hibernate @URL 的 URLValidator 先这样解析，失败即不通过）。只覆盖 JDK 内置协议与
/// URLStreamHandler#parseURL 的出错分支，规则与 Go 参照（go/internal/framework/web/javaurl.go，期望取自 JDK 实跑）一致：
/// <list type="bullet">
/// <item>去掉首尾 &lt;= U+0020 的字符与可选的 <c>url:</c> 前缀；<c>#</c> 之后是片段，不参与解析；</item>
/// <item>协议是第一个 <c>/</c> 之前、<c>:</c> 之前的部分（ASCII 字母开头，其后字母、数字、<c>+</c>、<c>-</c>、<c>.</c>），不区分大小写，
/// 须为 http、https、ftp、file、jar、mailto、jrt 之一；</item>
/// <item>jar：须含 <c>!/</c>，<c>!/</c> 之前的部分本身是合法 URL；mailto：不再检查；</item>
/// <item>其余：协议后以 <c>//</c> 开头（不是 <c>////</c>）时取到下一个 <c>/</c> 或 <c>?</c> 为 authority：含多个 <c>@</c> 时不解析主机；
/// <c>[</c> 开头须有 <c>]</c>（下标大于 2）且中间是 IPv6 地址，<c>]</c> 之后只能是 <c>:端口</c>；端口按 Integer.parseInt，
/// 为空时是 -1，小于 -1 不合法。</item>
/// </list>
/// </summary>
public static class UrlSpec
{
    public static bool CanParse(string spec)
    {
        spec = StringUtils.Trim(spec);
        if (spec.Length >= 4 && spec[..4].Equals("url:", StringComparison.OrdinalIgnoreCase))
        {
            spec = spec[4..];
        }
        var hash = spec.IndexOf('#', StringComparison.Ordinal);
        if (hash >= 0)
        {
            spec = spec[..hash];
        }
        var colon = spec.IndexOfAny([':', '/']);
        if (colon < 0 || spec[colon] != ':' || !IsProtocol(spec[..colon]))
        {
            return false;
        }
        var rest = spec[(colon + 1)..];
        switch (spec[..colon].ToLowerInvariant())
        {
            case "http" or "https" or "ftp" or "file" or "jrt":
                return IsAuthorityValid(rest);
            case "jar":
                var index = spec.IndexOf("!/", StringComparison.Ordinal);
                return index >= 0 && CanParse(spec[(colon + 1)..index]);
            case "mailto":
                return true;
            default:
                return false;
        }
    }

    private static bool IsProtocol(string protocol)
    {
        if (protocol.Length == 0)
        {
            return false;
        }
        for (var i = 0; i < protocol.Length; i++)
        {
            var c = protocol[i];
            var letter = char.IsAsciiLetter(c);
            if (i == 0 && !letter)
            {
                return false;
            }
            if (!letter && !char.IsAsciiDigit(c) && c != '.' && c != '+' && c != '-')
            {
                return false;
            }
        }
        return true;
    }

    private static bool IsAuthorityValid(string rest)
    {
        var query = rest.IndexOf('?', StringComparison.Ordinal);
        if (query >= 0)
        {
            rest = rest[..query];
        }
        if (rest.StartsWith("////", StringComparison.Ordinal) || !rest.StartsWith("//", StringComparison.Ordinal))
        {
            return true;
        }
        var authority = rest[2..];
        var slash = authority.IndexOf('/', StringComparison.Ordinal);
        if (slash >= 0)
        {
            authority = authority[..slash];
        }
        var host = authority;
        var at = authority.IndexOf('@', StringComparison.Ordinal);
        if (at >= 0)
        {
            if (at != authority.LastIndexOf('@'))
            {
                return true;
            }
            host = authority[(at + 1)..];
        }
        var port = "";
        if (host.StartsWith('['))
        {
            var end = host.IndexOf(']', StringComparison.Ordinal);
            if (end <= 2)
            {
                return false;
            }
            if (!IPAddress.TryParse(host[1..end], out var address) || address.AddressFamily != AddressFamily.InterNetworkV6)
            {
                return false;
            }
            var tail = host[(end + 1)..];
            if (tail.Length > 0)
            {
                if (tail[0] != ':')
                {
                    return false;
                }
                port = tail[1..];
            }
        }
        else
        {
            var index = host.IndexOf(':', StringComparison.Ordinal);
            if (index >= 0)
            {
                port = host[(index + 1)..];
            }
        }
        return port.Length == 0 || StringUtils.ParseInt(port, 32) is >= -1;
    }
}
