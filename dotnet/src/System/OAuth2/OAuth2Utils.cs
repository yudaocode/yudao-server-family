using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web.Json;

namespace Yudao.Module.System.OAuth2;

/// <summary>
/// OAuth2 开放接口的工具：Java OAuth2Utils（scope 拆分与拼接、重定向地址）、HttpUtils#obtainBasicAuthorization 的请求头部分、
/// HttpUtils#append（Spring UriComponentsBuilder）与 hutool CollUtil#containsAll。
/// <para>HttpUtils#append 只移植层级地址（http、https 与自定义协议，已编码或含空格、非 ASCII）。<c>mailto:x</c> 这类不透明地址按系统异常。</para>
/// </summary>
internal static partial class OAuth2Utils
{
    /// <summary>返回给调用方的令牌类型：AUTHORIZATION_BEARER 的小写。</summary>
    public const string TokenTypeBearer = "bearer";

    /// <summary>OAuth2Utils#buildScopes：hutool <c>StrUtil.split(scope, ' ')</c>，不去空白、不去空项；null 为空列表，空串为 <c>[""]</c>。</summary>
    public static List<string> BuildScopes(string? scope) => scope is null ? [] : [.. scope.Split(' ')];

    /// <summary>OAuth2Utils#buildScopeStr：null 得到 null，null 成员写成 <c>null</c>。</summary>
    public static string? BuildScopeStr(IReadOnlyList<string?>? scopes) => scopes is null ? null : string.Join(' ', scopes.Select(item => item ?? "null"));

    /// <summary>OAuth2Utils#getExpiresIn：到过期时间的整秒数，向零取整。</summary>
    public static long GetExpiresIn(DateTime expiresTime, DateTime now) => (expiresTime - now).Ticks / TimeSpan.TicksPerSecond;

    /// <summary>hutool CollUtil#containsAll：required 为空时为 true，否则 required 的成员都在 items 里。</summary>
    public static bool ContainsAll(IReadOnlyList<string?>? items, IReadOnlyList<string?> required) =>
        required.All(item => items is not null && items.Contains(item));

    /// <summary>
    /// Authorization 请求头里最后一个 <c>Basic </c> 之后的部分按 Base64 解码，第一个冒号之前是 client_id，之后是 client_secret；
    /// 没有这一部分时返回 null，调用方改取 client_id、client_secret 参数。
    /// </summary>
    public static (string ClientId, string ClientSecret)? ParseBasicHeader(string? authorization)
    {
        const string prefix = "Basic ";
        var index = authorization?.LastIndexOf(prefix, StringComparison.Ordinal) ?? -1;
        var encoded = index < 0 ? "" : authorization![(index + prefix.Length)..];
        if (!StringUtils.HasText(encoded))
        {
            return null;
        }
        var decoded = DecodeBase64(encoded);
        var colon = decoded.IndexOf(':', StringComparison.Ordinal);
        return colon < 0 ? (decoded, "") : (decoded[..colon], decoded[(colon + 1)..]);
    }

    /// <summary>hutool Base64.decodeStr：忽略字母表以外的字符，标准与 URL 安全字母表都接受，结果按 UTF-8 读取。</summary>
    private static string DecodeBase64(string text)
    {
        var builder = new StringBuilder(text.Length + 3);
        foreach (var c in text)
        {
            if (char.IsAsciiLetterOrDigit(c) || c is '+' or '/')
            {
                builder.Append(c);
            }
            else if (c is '-' or '_')
            {
                builder.Append(c == '-' ? '+' : '/');
            }
        }
        if (builder.Length % 4 == 1)
        {
            // 末尾多出的一个字符不足一个字节
            builder.Length--;
        }
        builder.Append('=', (4 - builder.Length % 4) % 4);
        return Encoding.UTF8.GetString(Convert.FromBase64String(builder.ToString()));
    }

    /// <summary>
    /// <c>JsonUtils.parseObject(text, Map.class)</c>：null、空串与 JSON null 为 null；不是对象时按系统异常。
    /// </summary>
    public static JsonValue? ParseJsonMap(string? text)
    {
        if (string.IsNullOrEmpty(text))
        {
            return null;
        }
        var value = JsonValue.ParseFirst(text);
        if (value.IsNull)
        {
            return null;
        }
        return value.Kind == JsonKind.Object ? value : throw new InvalidOperationException("JSON 不是对象，无法读成 Map");
    }

    /// <summary>OAuth2Utils#buildAuthorizationCodeRedirectUri：code、state 写在查询串。</summary>
    public static string BuildAuthorizationCodeRedirectUri(string redirectUri, string code, string? state)
    {
        List<UriVariable> query = [new("code", "code", code)];
        AddState(query, state);
        return Append(redirectUri, query, fragment: false);
    }

    /// <summary>
    /// OAuth2Utils#buildImplicitRedirectUri：fragment 里依次是 access_token、token_type、state、expires_in、scope 与客户端附加信息里非 null 的成员。
    /// </summary>
    public static string BuildImplicitRedirectUri(string redirectUri, string accessToken, string? state, long expiresIn,
        IReadOnlyList<string> scopes, JsonValue? additionalInformation)
    {
        List<UriVariable> query = [new("access_token", "access_token", accessToken), new("token_type", "token_type", TokenTypeBearer)];
        AddState(query, state);
        query.Add(new("expires_in", "expires_in", expiresIn.ToString(CultureInfo.InvariantCulture)));
        if (scopes.Count > 0)
        {
            query.Add(new("scope", "scope", BuildScopeStr(scopes)!));
        }
        for (var i = 0; i < (additionalInformation?.Keys.Count ?? 0); i++)
        {
            if (additionalInformation!.Items[i] is { IsNull: false } value)
            {
                query.Add(new("extra_" + additionalInformation.Keys[i], additionalInformation.Keys[i], value.ToJavaString()));
            }
        }
        return Append(redirectUri, query, fragment: true);
    }

    /// <summary>OAuth2Utils#buildUnsuccessfulRedirect：response_type 含 code 时写在查询串，否则写在 fragment。</summary>
    public static string BuildUnsuccessfulRedirect(string redirectUri, string responseType, string? state, string error, string description)
    {
        List<UriVariable> query = [new("error", "error", error), new("error_description", "error_description", description)];
        AddState(query, state);
        return Append(redirectUri, query, fragment: !responseType.Contains("code", StringComparison.Ordinal));
    }

    private static void AddState(List<UriVariable> query, string? state)
    {
        if (state is not null)
        {
            query.Add(new("state", "state", state));
        }
    }

    /// <summary>一个参数：模板变量名、写进地址的参数名与值。</summary>
    private sealed record UriVariable(string Variable, string Name, string Value);

    /// <summary>
    /// HttpUtils#append。查询串模式：参数名与值按 QUERY_PARAM 规则编码（<c>+</c> 不编码，<c>&amp;</c>、<c>=</c>、空格与 <c>%</c> 编码），追加在已有参数之后。
    /// fragment 模式：原有 fragment（已解码）后接 <c>名=值</c>，整体按 FRAGMENT 规则编码（<c>&amp;</c>、<c>=</c> 不编码）。
    /// </summary>
    private static string Append(string redirectUri, List<UriVariable> query, bool fragment)
    {
        var uri = UriParts.Parse(redirectUri);
        if (!uri.IsEncoded())
        {
            uri.Quote();
        }
        if (fragment)
        {
            var template = new StringBuilder(uri.Fragment is null ? "" : Uri.UnescapeDataString(uri.Fragment));
            foreach (var item in query)
            {
                template.Append(template.Length > 0 ? "&" : "").Append(item.Name).Append("={").Append(item.Variable).Append('}');
            }
            var values = query.ToDictionary(item => item.Variable, item => item.Value, StringComparer.Ordinal);
            var expanded = VariablePattern().Replace(template.ToString(), match => values.TryGetValue(match.Groups[1].Value, out var value)
                ? value
                : throw new InvalidOperationException($"重定向地址的 fragment 含未知变量 {match.Value}"));
            uri.Fragment = Encode(expanded, IsFragment);
        }
        else
        {
            uri.AddQuery(string.Join('&', query.Select(item => Encode(item.Name, IsQueryParam) + "=" + Encode(item.Value, IsQueryParam))));
        }
        return uri.ToString();
    }

    // ---------- HierarchicalUriComponents.Type 各部分允许不编码的字符 ----------

    private static bool IsUnreserved(char c) => char.IsAsciiLetterOrDigit(c) || c is '-' or '.' or '_' or '~';

    private static bool IsSubDelimiter(char c) => c is '!' or '$' or '&' or '\'' or '(' or ')' or '*' or '+' or ',' or ';' or '=';

    private static bool IsPathChar(char c) => IsUnreserved(c) || IsSubDelimiter(c) || c is ':' or '@';

    private static bool IsPath(char c) => IsPathChar(c) || c == '/';

    private static bool IsFragment(char c) => IsPathChar(c) || c is '/' or '?';

    private static bool IsQueryParam(char c) => IsFragment(c) && c is not ('=' or '&');

    private static bool IsHost(char c) => IsUnreserved(c) || IsSubDelimiter(c);

    private static bool IsUserInfo(char c) => IsHost(c) || c == ':';

    /// <summary>encodeUriComponent：按 UTF-8 字节，不在允许集里的写成大写 <c>%XX</c>。</summary>
    private static string Encode(string text, Func<char, bool> allowed)
    {
        var builder = new StringBuilder(text.Length + 16);
        foreach (var value in Encoding.UTF8.GetBytes(text))
        {
            if (value < 0x80 && allowed((char)value))
            {
                builder.Append((char)value);
            }
            else
            {
                builder.Append('%').Append(value.ToString("X2", CultureInfo.InvariantCulture));
            }
        }
        return builder.ToString();
    }

    /// <summary>verifyUriComponent：<c>%</c> 后必须是两位十六进制，其余字符必须在允许集里。</summary>
    private static bool IsValidEncoded(string? text, Func<char, bool> allowed)
    {
        for (var i = 0; i < (text?.Length ?? 0); i++)
        {
            if (text![i] == '%')
            {
                if (i + 2 >= text.Length || !char.IsAsciiHexDigit(text[i + 1]) || !char.IsAsciiHexDigit(text[i + 2]))
                {
                    return false;
                }
                i += 2;
            }
            else if (text[i] >= 0x80 || !allowed(text[i]))
            {
                return false;
            }
        }
        return true;
    }

    /// <summary>java.net.URI 多参数构造器的引用规则：<c>%</c> 一律引用；ASCII 里不在允许集的引用；非 ASCII 只引用空白与控制字符。</summary>
    private static string QuoteForUri(string text, string punctuation)
    {
        var builder = new StringBuilder(text.Length + 16);
        foreach (var rune in text.EnumerateRunes())
        {
            var keep = rune.IsAscii
                ? char.IsAsciiLetterOrDigit((char)rune.Value) || "-_.!~*'()".Contains((char)rune.Value, StringComparison.Ordinal)
                    || punctuation.Contains((char)rune.Value, StringComparison.Ordinal)
                : !Rune.IsWhiteSpace(rune) && !Rune.IsControl(rune);
            builder.Append(keep ? rune.ToString() : Encode(rune.ToString(), static _ => false));
        }
        return builder.ToString();
    }

    [GeneratedRegex(@"\{([^/]+?)\}")]
    private static partial Regex VariablePattern();

    [GeneratedRegex(@"([^&=]+)(=?)([^&]+)?")]
    private static partial Regex QueryPattern();

    [GeneratedRegex(@"^(([^:/?#\\]+):)?(//(([^@\[/?#]*)@)?(\[[0-9a-fA-F:.]*[%\p{L}\p{N}]*\]|[^\[/?#:]*)(:([^/?#]*))?)?([^?#]*)(\?([^#]*))?(#(.*))?$",
        RegexOptions.Singleline)]
    private static partial Regex UriPattern();

    /// <summary>UriComponentsBuilder 里的各部分。查询参数按名字分组（LinkedMultiValueMap），值为 null 表示没有等号。</summary>
    private sealed class UriParts
    {
        private readonly List<string> _names = [];
        private Dictionary<string, List<string?>> _query = new(StringComparer.Ordinal);
        private string? _scheme;
        private string? _userInfo;
        private string? _host;
        private string? _port;
        private string _path = "";

        public string? Fragment { get; set; }

        /// <summary>UriComponentsBuilder#fromUriString。</summary>
        public static UriParts Parse(string text)
        {
            var match = UriPattern().Match(text);
            if (!match.Success)
            {
                throw new InvalidOperationException("重定向地址不是有效的 URI");
            }
            string? Group(int index) => match.Groups[index].Success ? match.Groups[index].Value : null;
            var parts = new UriParts
            {
                _scheme = Group(2),
                _userInfo = Group(5),
                _host = Group(6),
                _port = string.IsNullOrEmpty(Group(8)) ? null : Group(8),
                _path = match.Groups[9].Value,
                Fragment = StringUtils.HasText(Group(13)) ? Group(13) : null,
            };
            if (parts._scheme is { } scheme && (!text[scheme.Length..].StartsWith(":/", StringComparison.Ordinal)
                || (scheme.StartsWith("http", StringComparison.Ordinal) && string.IsNullOrEmpty(parts._host))))
            {
                throw new InvalidOperationException("不支持的重定向地址");
            }
            parts.AddQuery(match.Groups[11].Value);
            return parts;
        }

        public void AddQuery(string query)
        {
            foreach (Match match in QueryPattern().Matches(query))
            {
                Add(match.Groups[1].Value, match.Groups[3].Success ? match.Groups[3].Value : match.Groups[2].Length > 0 ? "" : null);
            }
        }

        private void Add(string name, string? value)
        {
            if (!_query.TryGetValue(name, out var values))
            {
                _names.Add(name);
                _query[name] = values = [];
            }
            values.Add(value);
        }

        /// <summary>build(true) 的校验：各部分字符都合法，<c>%</c> 后是两位十六进制。</summary>
        public bool IsEncoded() =>
            IsValidEncoded(_scheme, c => char.IsAsciiLetterOrDigit(c) || c is '+' or '-' or '.')
            && IsValidEncoded(_userInfo, IsUserInfo)
            && (_host?.StartsWith('[') == true || IsValidEncoded(_host, IsHost))
            && (_port is null || _port.All(char.IsAsciiDigit))
            && IsValidEncoded(_path, IsPath)
            && _query.All(pair => IsValidEncoded(pair.Key, IsQueryParam) && pair.Value.All(value => IsValidEncoded(value, IsQueryParam)))
            && IsValidEncoded(Fragment, IsFragment);

        /// <summary>校验不通过时的回退：<c>builder.build().toUri()</c> 再 <c>fromUri</c>，各部分按 java.net.URI 的规则引用。</summary>
        public void Quote()
        {
            const string queryPunctuation = ";/?:@&=+$,[]";
            var (names, query) = (_names.ToList(), _query);
            _names.Clear();
            _query = new Dictionary<string, List<string?>>(StringComparer.Ordinal);
            foreach (var name in names)
            {
                foreach (var value in query[name])
                {
                    Add(QuoteForUri(name, queryPunctuation), value is null ? null : QuoteForUri(value, queryPunctuation));
                }
            }
            _userInfo = _userInfo is null ? null : QuoteForUri(_userInfo, ";:&=+$,");
            _path = QuoteForUri(_path, ";/:@&=+$,");
            Fragment = Fragment is null ? null : QuoteForUri(Fragment, queryPunctuation);
        }

        public override string ToString()
        {
            var builder = new StringBuilder();
            if (_scheme is not null)
            {
                builder.Append(_scheme).Append(':');
            }
            if (_userInfo is not null || _host is not null)
            {
                builder.Append("//").Append(_userInfo is null ? "" : _userInfo + "@").Append(_host).Append(_port is null ? "" : ":" + _port);
            }
            if (_path.Length > 0)
            {
                builder.Append(builder.Length > 0 && _path[0] != '/' ? "/" : "").Append(_path);
            }
            if (_names.Count > 0)
            {
                builder.Append('?').AppendJoin('&', _names.SelectMany(name => _query[name].Select(value => value is null ? name : name + "=" + value)));
            }
            return builder.Append(Fragment is null ? "" : "#" + Fragment).ToString();
        }
    }
}
