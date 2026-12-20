using System.Net;
using System.Net.Http.Headers;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Text;
using System.Text.Json.Nodes;
using Microsoft.Extensions.Logging;

namespace Yudao.Module.System.Social.Provider;

/// <summary>一次授权请求：已绑定平台、凭据与回调地址（Java buildAuthRequest 得到的 JustAuth AuthRequest）。含密钥，不要写进日志。</summary>
internal sealed record SocialAuthRequest(SocialSource Source, SocialCredentials Credentials, string RedirectUri)
{
    public override string ToString() => $"SocialAuthRequest({Source.Name()})";
}

/// <summary>
/// 社交平台客户端，照 Go <c>provider/client.go</c>（JustAuth 1.16.7 的移植）。并发安全。
/// <list type="bullet">
/// <item>出站请求不跟随重定向、不走代理（JustAuth 的 HTTP 客户端默认不走代理，请求里的密钥与授权码不经过代理）；连接 10 秒、整体 30 秒；
/// 响应体上限 8 MiB。与 JustAuth 一样不看 HTTP 状态码：非 2xx 的 JSON 照常按平台错误码处理，非 JSON 为固定文案。</item>
/// <item>平台返回的错误只给本地文案与平台错误码，平台的 message/errmsg 原文不进入返回与日志；网络错误只记固定分类，不记请求地址与底层错误文本。</item>
/// <item>服务端请求的查询参数都做表单编码（JustAuth 原样拼接）；授权地址中的 client_id、agentid 编码，回调地址按 JustAuth 原样（公众号编码）。</item>
/// </list>
/// </summary>
internal sealed partial class SocialPlatformClient : IDisposable
{
    /// <summary>平台错误码的最大长度。</summary>
    private const int PlatformCodeMaxChars = 64;

    /// <summary>单个响应体读取上限。</summary>
    internal const int MaxResponseBytes = 8 << 20;

    /// <summary>登录回传 state 的长度上限（字节）。超过时不查缓存，按 Illegal state 处理（Java 无此上限，但同样查不到）。</summary>
    internal const int MaxStateBytes = 128;

    /// <summary>JustAuth AuthChecker#isSupportedAuth 允许的回调地址前缀（含编码形式）。</summary>
    private static readonly string[] RedirectPrefixes = ["http://", "https://", "http%3A%2F%2F", "https%3A%2F%2F"];

    private readonly HttpClient _http;
    private readonly string? _baseOverride;
    private readonly ISocialStateStore _state;
    private readonly ILogger _logger;

    /// <param name="handler">测试替换；null 时用不跟随重定向、不走代理的 <see cref="SocketsHttpHandler"/>。</param>
    /// <param name="baseOverride">测试开关：所有请求改发到该地址（如 http://127.0.0.1:8080），路径与查询串不变，Host 头保留平台域名。</param>
    public SocialPlatformClient(HttpMessageHandler? handler, string? baseOverride, ISocialStateStore state, ILogger logger)
    {
        handler ??= new SocketsHttpHandler
        {
            AllowAutoRedirect = false,
            UseProxy = false,
            ConnectTimeout = TimeSpan.FromSeconds(10),
            PooledConnectionIdleTimeout = TimeSpan.FromSeconds(60),
        };
        _http = new HttpClient(handler, disposeHandler: true) { Timeout = TimeSpan.FromSeconds(30) };
        _baseOverride = string.IsNullOrEmpty(baseOverride) ? null : baseOverride.TrimEnd('/');
        _state = state;
        _logger = logger;
    }

    public void Dispose() => _http.Dispose();

    /// <summary>
    /// Java buildAuthRequest 中凭据与回调地址的校验：平台类型未知报「社交平台未开启」，凭据不完整报「社交平台未配置」，支付宝小程序报
    /// 「暂不支持支付宝小程序授权」，再按 JustAuth 构造器检查（参数不全、回调地址不合法）。redirectUri 为 null 表示管理端登录、绑定不传。
    /// </summary>
    public static SocialAuthRequest NewRequest(int socialType, SocialCredentials credentials, string? redirectUri)
    {
        if (SocialSources.Of(socialType) is not { } source)
        {
            throw new SocialAuthException(SocialAuthException.StatusFailure, "社交平台未开启");
        }
        if (!credentials.Complete(source))
        {
            throw new SocialAuthException(SocialAuthException.StatusFailure, "社交平台未配置");
        }
        if (source == SocialSource.Alipay)
        {
            throw new SocialAuthException(SocialAuthException.StatusFailure, "暂不支持支付宝小程序授权");
        }
        var redirect = redirectUri ?? "";
        Check(source, credentials, redirect);
        return new SocialAuthRequest(source, credentials, redirect);
    }

    /// <summary>对应 JustAuth 构造器：AuthChecker.isSupportedAuth 与 checkConfig。</summary>
    internal static void Check(SocialSource source, SocialCredentials credentials, string redirectUri)
    {
        var supported = credentials.ClientId.Length > 0 && credentials.ClientSecret.Length > 0;
        if (supported && source == SocialSource.WeChatEnterprise)
        {
            supported = credentials.AgentId.Length > 0;
        }
        if (!supported)
        {
            throw SocialAuthException.Status(SocialAuthException.StatusParameterIncomplete, "Parameter incomplete", source);
        }
        if (!source.IgnoreCheckRedirectUri()
            && !RedirectPrefixes.Any(prefix => redirectUri.StartsWith(prefix, StringComparison.Ordinal)))
        {
            throw SocialAuthException.Status(SocialAuthException.StatusIllegalRedirectUri, "Illegal redirect uri", source);
        }
    }

    /// <summary>
    /// 生成授权地址并把 state 写入缓存（binding 为「租户:用户类型:平台:社交客户端编号」）。小程序、支付宝返回 null（JustAuth 抛
    /// UnsupportedOperationException，此时不写缓存）；Redis 故障照常抛出（系统异常）。
    /// </summary>
    public async Task<string?> AuthorizeUrlAsync(SocialAuthRequest request, string state, string binding)
    {
        Check(request.Source, request.Credentials, request.RedirectUri);
        var (cred, redirect) = (request.Credentials, request.RedirectUri);
        var clientId = FormEncode(cred.ClientId);
        string url;
        switch (request.Source)
        {
            case SocialSource.WeChatMiniProgram or SocialSource.Alipay:
                return null;
            case SocialSource.Gitee:
                url = DefaultAuthorize("https://gitee.com/oauth/authorize", clientId, redirect, state, "user_info");
                break;
            case SocialSource.QQ:
                url = DefaultAuthorize("https://graph.qq.com/oauth2.0/authorize", clientId, redirect, state, "get_user_info");
                break;
            case SocialSource.Weibo:
                url = DefaultAuthorize("https://api.weibo.com/oauth2/authorize", clientId, redirect, state, "all");
                break;
            case SocialSource.DingTalkV2:
                url = BuildUrl("https://login.dingtalk.com/oauth2/challenge.htm",
                [
                    ("response_type", "code"), ("client_id", clientId), ("scope", "openid"), ("redirect_uri", redirect), ("prompt", "consent"),
                    ("org_type", ""), ("corpId", ""), ("exclusiveLogin", "false"), ("exclusiveCorpId", ""), ("state", state),
                ]);
                break;
            case SocialSource.WeChatEnterprise:
                url = BuildUrl("https://open.work.weixin.qq.com/wwopen/sso/qrConnect",
                [
                    ("appid", clientId), ("agentid", FormEncode(cred.AgentId)), ("redirect_uri", redirect), ("state", state), ("lang", "zh"),
                ]);
                break;
            case SocialSource.WeChatOpen:
                url = BuildUrl("https://open.weixin.qq.com/connect/qrconnect",
                [
                    ("response_type", "code"), ("appid", clientId), ("redirect_uri", redirect), ("scope", "snsapi_login"), ("state", state),
                ]);
                break;
            case SocialSource.WeChatMp:
                url = BuildUrl("https://open.weixin.qq.com/connect/oauth2/authorize",
                [
                    ("appid", clientId), ("redirect_uri", JustAuthEncode(redirect)), ("response_type", "code"), ("scope", "snsapi_userinfo"),
                    ("state", state + "#wechat_redirect"),
                ]);
                break;
            default:
                throw new InvalidOperationException($"社交平台 {request.Source} 未知");
        }
        await _state.SaveAsync(state, binding).ConfigureAwait(false);
        return url;
    }

    /// <summary>
    /// 对应 JustAuth login：构造检查 → 校验 code → 校验 state（未忽略时）→ 换取令牌 → 获取用户。授权失败抛 <see cref="SocialAuthException"/>；
    /// Redis 故障等其它异常按系统异常处理。state 的值等于 binding 时原子删除并通过，不等时不删除、不通过。
    /// </summary>
    public async Task<SocialAuthUser> LoginAsync(SocialAuthRequest request, string code, string state, string binding)
    {
        var source = request.Source;
        Check(source, request.Credentials, request.RedirectUri);
        if (code.Length == 0)
        {
            throw SocialAuthException.Status(SocialAuthException.StatusIllegalCode, "Illegal code", source);
        }
        if (!source.IgnoreCheckState())
        {
            // 服务端签发的 state 为 32 位十六进制，空值或超长的输入直接判非法，不查缓存
            var ok = state.Length > 0 && Encoding.UTF8.GetByteCount(state) <= MaxStateBytes
                && await _state.ConsumeAsync(state, binding).ConfigureAwait(false);
            if (!ok)
            {
                throw SocialAuthException.Status(SocialAuthException.StatusIllegalState, "Illegal state", source);
            }
        }
        return source switch
        {
            SocialSource.DingTalkV2 => await DingTalkLoginAsync(request, code).ConfigureAwait(false),
            SocialSource.WeChatEnterprise => await WeComLoginAsync(request, code).ConfigureAwait(false),
            SocialSource.WeChatMp => await WeChatMpLoginAsync(request, code).ConfigureAwait(false),
            SocialSource.WeChatMiniProgram => await WeChatMiniLoginAsync(request, code).ConfigureAwait(false),
            // 构造时已因回调地址为空失败；回调地址非空时（仅授权地址接口）不会走到这里
            _ => throw SocialAuthException.Failure("暂不支持该平台的授权码登录", source),
        };
    }

    // ---------- 钉钉（新版） ----------

    private async Task<SocialAuthUser> DingTalkLoginAsync(SocialAuthRequest request, string code)
    {
        const string Host = "api.dingtalk.com";
        var source = request.Source;
        var body = SocialJson.Marshal(new JsonObject
        {
            ["grantType"] = "authorization_code",
            ["clientId"] = request.Credentials.ClientId,
            ["clientSecret"] = request.Credentials.ClientSecret,
            ["code"] = code,
        });
        var obj = await SendAsync(source, HttpMethod.Post, Host, "/v1.0/oauth2/userAccessToken", [], Encoding.UTF8.GetBytes(body))
            .ConfigureAwait(false);
        if (!SocialJson.Has(obj, "accessToken"))
        {
            throw SocialAuthException.Failure(PlatformError(SocialJson.GetString(obj, "code")), source);
        }
        var token = new SocialAuthToken
        {
            AccessToken = SocialJson.GetString(obj, "accessToken"),
            RefreshToken = SocialJson.GetString(obj, "refreshToken"),
            ExpireIn = SocialJson.GetInt(obj, "expireIn"),
            CorpId = SocialJson.GetString(obj, "corpId"),
        };
        var user = await SendAsync(source, HttpMethod.Get, Host, "/v1.0/contact/users/me",
            [("x-acs-dingtalk-access-token", token.AccessToken ?? "")], null).ConfigureAwait(false);
        token.OpenId = SocialJson.GetString(user, "openId");
        token.UnionId = SocialJson.GetString(user, "unionId");
        return new SocialAuthUser
        {
            Uuid = SocialJson.GetString(user, "unionId") ?? "",
            Nickname = SocialJson.GetString(user, "nick"),
            Avatar = SocialJson.GetString(user, "avatarUrl"),
            Token = token,
            RawUserInfo = user,
        };
    }

    // ---------- 企业微信（扫码） ----------

    /// <summary>AbstractAuthWeChatEnterpriseRequest#checkResponse：errcode 非 0 时失败。</summary>
    private static void WeComCheck(JsonObject obj, SocialSource source)
    {
        var errcode = SocialJson.GetInt(obj, "errcode");
        if (SocialJson.Has(obj, "errcode") && errcode != 0)
        {
            throw SocialAuthException.Failure(PlatformError(errcode.ToString(global::System.Globalization.CultureInfo.InvariantCulture)), source);
        }
    }

    private async Task<SocialAuthUser> WeComLoginAsync(SocialAuthRequest request, string code)
    {
        const string Host = "qyapi.weixin.qq.com";
        var source = request.Source;
        async Task<JsonObject> GetAsync(string path, params (string, string)[] parameters)
        {
            var obj = await SendAsync(source, HttpMethod.Get, Host, Query(path, parameters), [], null).ConfigureAwait(false);
            WeComCheck(obj, source);
            return obj;
        }
        var tokenObj = await GetAsync("/cgi-bin/gettoken", ("corpid", request.Credentials.ClientId), ("corpsecret", request.Credentials.ClientSecret))
            .ConfigureAwait(false);
        var token = new SocialAuthToken
        {
            AccessToken = SocialJson.GetString(tokenObj, "access_token"),
            ExpireIn = SocialJson.GetInt(tokenObj, "expires_in"),
            Code = code,
        };
        var accessToken = token.AccessToken ?? "";
        var info = await GetAsync("/cgi-bin/user/getuserinfo", ("access_token", accessToken), ("code", code)).ConfigureAwait(false);
        if (!SocialJson.Has(info, "UserId"))
        {
            throw SocialAuthException.Status(SocialAuthException.StatusUnidentifiedPlatform, "Unidentified platform", source);
        }
        var userId = SocialJson.GetString(info, "UserId") ?? "";
        var userTicket = SocialJson.GetString(info, "user_ticket") ?? "";
        var detail = await GetAsync("/cgi-bin/user/get", ("access_token", accessToken), ("userid", userId)).ConfigureAwait(false);
        if (userTicket.Length > 0)
        {
            var body = SocialJson.Marshal(new JsonObject { ["user_ticket"] = userTicket });
            var sensitive = await SendAsync(source, HttpMethod.Post, Host, Query("/cgi-bin/auth/getuserdetail", [("access_token", accessToken)]),
                [], Encoding.UTF8.GetBytes(body)).ConfigureAwait(false);
            WeComCheck(sensitive, source);
            foreach (var (key, item) in sensitive.ToList())
            {
                detail[key] = item?.DeepClone();
            }
        }
        return new SocialAuthUser
        {
            Uuid = userId,
            Nickname = SocialJson.GetString(detail, "alias"),
            Avatar = SocialJson.GetString(detail, "avatar"),
            Token = token,
            RawUserInfo = detail,
        };
    }

    // ---------- 微信公众号 ----------

    /// <summary>AuthWeChatMpRequest#checkResponse：只要有 errcode 就失败（包括 0），错误码取平台的，文案为本地文案，无后缀。</summary>
    private static void WeChatMpCheck(JsonObject obj)
    {
        if (SocialJson.Has(obj, "errcode"))
        {
            var errcode = SocialJson.GetInt(obj, "errcode");
            throw new SocialAuthException(errcode, PlatformError(errcode.ToString(global::System.Globalization.CultureInfo.InvariantCulture)));
        }
    }

    private async Task<SocialAuthUser> WeChatMpLoginAsync(SocialAuthRequest request, string code)
    {
        const string Host = "api.weixin.qq.com";
        var source = request.Source;
        var obj = await SendAsync(source, HttpMethod.Get, Host, Query("/sns/oauth2/access_token",
        [
            ("appid", request.Credentials.ClientId), ("secret", request.Credentials.ClientSecret), ("code", code),
            ("grant_type", "authorization_code"),
        ]), [], null).ConfigureAwait(false);
        WeChatMpCheck(obj);
        var token = new SocialAuthToken
        {
            AccessToken = SocialJson.GetString(obj, "access_token"),
            RefreshToken = SocialJson.GetString(obj, "refresh_token"),
            ExpireIn = SocialJson.GetInt(obj, "expires_in"),
            OpenId = SocialJson.GetString(obj, "openid"),
            Scope = SocialJson.GetString(obj, "scope"),
            SnapshotUser = SocialJson.GetInt(obj, "is_snapshotuser") == 1,
        };
        var openId = token.OpenId ?? "";
        if (token.Scope is { Length: > 0 } scope && !scope.Contains("snsapi_userinfo", StringComparison.Ordinal))
        {
            // snsapi_base：不取用户信息，原始数据是令牌去掉 null 的各项（fastjson 序列化不输出 null）
            var raw = SocialJson.TokenObject(token);
            foreach (var key in raw.Where(pair => pair.Value is null).Select(pair => pair.Key).ToList())
            {
                raw.Remove(key);
            }
            return new SocialAuthUser { Uuid = openId, Token = token, RawUserInfo = raw };
        }
        var user = await SendAsync(source, HttpMethod.Get, Host, Query("/sns/userinfo",
            [("access_token", token.AccessToken ?? ""), ("openid", openId), ("lang", "zh_CN")]), [], null).ConfigureAwait(false);
        WeChatMpCheck(user);
        if (SocialJson.Has(user, "unionid"))
        {
            token.UnionId = SocialJson.GetString(user, "unionid");
        }
        return new SocialAuthUser
        {
            Uuid = openId,
            Nickname = SocialJson.GetString(user, "nickname"),
            Avatar = SocialJson.GetString(user, "headimgurl"),
            Token = token,
            RawUserInfo = user,
        };
    }

    // ---------- 微信小程序 ----------

    private async Task<SocialAuthUser> WeChatMiniLoginAsync(SocialAuthRequest request, string code)
    {
        var obj = await SendAsync(request.Source, HttpMethod.Get, "api.weixin.qq.com", Query("/sns/jscode2session",
        [
            ("appid", request.Credentials.ClientId), ("secret", request.Credentials.ClientSecret), ("js_code", code),
            ("grant_type", "authorization_code"),
        ]), [], null).ConfigureAwait(false);
        if (SocialJson.GetInt(obj, "errcode") is var errcode and not 0)
        {
            throw new SocialAuthException(errcode, PlatformError(errcode.ToString(global::System.Globalization.CultureInfo.InvariantCulture)));
        }
        var openId = SocialJson.GetString(obj, "openid");
        return new SocialAuthUser
        {
            Uuid = openId ?? "",
            Nickname = "",
            Avatar = "",
            Token = new SocialAuthToken
            {
                OpenId = openId,
                UnionId = SocialJson.GetString(obj, "unionid"),
                AccessToken = SocialJson.GetString(obj, "session_key"),
            },
        };
    }

    // ---------- HTTP ----------

    private sealed class ResponseTooLargeException() : Exception("响应体过大");

    /// <summary>
    /// 请求平台并解析为 JSON 对象。网络错误、超长与非 JSON 响应只给本地文案，运行日志只记固定分类、状态码与长度，不记请求地址、响应原文与
    /// 底层错误文本。
    /// </summary>
    private async Task<JsonObject> SendAsync(SocialSource source, HttpMethod method, string host, string pathAndQuery,
        IReadOnlyList<(string Name, string Value)> headers, byte[]? body)
    {
        var target = (_baseOverride ?? "https://" + host) + pathAndQuery;
        int status = 0;
        byte[] text;
        try
        {
            using var request = new HttpRequestMessage(method, new Uri(target, UriKind.Absolute));
            request.Headers.Host = host;
            foreach (var (name, headerValue) in headers)
            {
                request.Headers.TryAddWithoutValidation(name, headerValue);
            }
            if (body is not null)
            {
                request.Content = new ByteArrayContent(body);
                request.Content.Headers.ContentType = new MediaTypeHeaderValue("application/json");
            }
            using var response = await _http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead).ConfigureAwait(false);
            status = (int)response.StatusCode;
            text = await ReadLimitedAsync(response.Content).ConfigureAwait(false);
        }
        catch (ResponseTooLargeException)
        {
            LogRequestFailed(_logger, source.Name(), status, "响应体超过上限");
            throw SocialAuthException.Failure("社交平台响应过大", source);
        }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException or IOException or UriFormatException
                                      or InvalidOperationException or FormatException)
        {
            LogRequestFailed(_logger, source.Name(), status, Describe(e));
            throw SocialAuthException.Failure("请求社交平台失败", source);
        }
        if (!SocialJson.TryParse(text, out var value) || value is not JsonObject obj)
        {
            LogNotJson(_logger, source.Name(), status, text.Length);
            throw SocialAuthException.Failure("社交平台响应不是合法的 JSON", source);
        }
        if (status is < 200 or > 299)
        {
            LogNon2xx(_logger, source.Name(), status);
        }
        return obj;
    }

    private static async Task<byte[]> ReadLimitedAsync(HttpContent content)
    {
        var stream = await content.ReadAsStreamAsync().ConfigureAwait(false);
        await using (stream.ConfigureAwait(false))
        {
            using var buffer = new MemoryStream();
            var chunk = new byte[81920];
            int read;
            while ((read = await stream.ReadAsync(chunk).ConfigureAwait(false)) > 0)
            {
                await buffer.WriteAsync(chunk.AsMemory(0, read)).ConfigureAwait(false);
                if (buffer.Length > MaxResponseBytes)
                {
                    throw new ResponseTooLargeException();
                }
            }
            return buffer.ToArray();
        }
    }

    /// <summary>网络错误的固定分类，只用于运行日志；不输出底层错误文本（可能有请求地址、查询串里的密钥与授权码，或平台可控的内容）。</summary>
    internal static string Describe(Exception e)
    {
        switch (e)
        {
            case TaskCanceledException:
                return "超时";
            case HttpRequestException http:
                if (http.InnerException is AuthenticationException)
                {
                    return "证书校验失败";
                }
                if (http.InnerException is SocketException { SocketErrorCode: SocketError.ConnectionRefused })
                {
                    return "连接被拒绝";
                }
                return http.HttpRequestError switch
                {
                    HttpRequestError.NameResolutionError => "域名解析失败",
                    HttpRequestError.SecureConnectionError => "TLS 握手失败",
                    HttpRequestError.ConnectionError => "网络错误（connect）",
                    HttpRequestError.ResponseEnded => "连接被关闭",
                    _ => "请求失败",
                };
            case IOException:
                return "连接被关闭";
            default:
                return "请求失败";
        }
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "[social] 请求社交平台失败 source={Source} status={Status} error={Error}")]
    private static partial void LogRequestFailed(ILogger logger, string source, int status, string error);

    [LoggerMessage(Level = LogLevel.Warning, Message = "[social] 社交平台的响应不是 JSON 对象 source={Source} status={Status} length={Length}")]
    private static partial void LogNotJson(ILogger logger, string source, int status, int length);

    [LoggerMessage(Level = LogLevel.Warning, Message = "[social] 社交平台返回非 2xx 状态 source={Source} status={Status}")]
    private static partial void LogNon2xx(ILogger logger, string source, int status);

    // ---------- 辅助 ----------

    /// <summary>按 application/x-www-form-urlencoded 编码 UTF-8 字节：字母数字与 <c>*-._</c> 保留，空格为 +。</summary>
    internal static string FormEncode(string value)
    {
        const string Hex = "0123456789ABCDEF";
        var builder = new StringBuilder();
        foreach (var b in Encoding.UTF8.GetBytes(value))
        {
            var ch = (char)b;
            if (ch is >= 'a' and <= 'z' or >= 'A' and <= 'Z' or >= '0' and <= '9' or '*' or '-' or '.' or '_')
            {
                builder.Append(ch);
            }
            else if (ch == ' ')
            {
                builder.Append('+');
            }
            else
            {
                builder.Append('%').Append(Hex[b >> 4]).Append(Hex[b & 15]);
            }
        }
        return builder.ToString();
    }

    /// <summary>JustAuth 1.16.7 GlobalAuthUtils#urlEncode：URLEncoder.encode 后把 + 换成 %20、* 换成 %2A。只有公众号授权地址的 redirect_uri 用它。</summary>
    internal static string JustAuthEncode(string value) =>
        FormEncode(value).Replace("+", "%20", StringComparison.Ordinal).Replace("*", "%2A", StringComparison.Ordinal);

    /// <summary>服务端请求的查询串（编码）。</summary>
    internal static string Query(string path, IEnumerable<(string Name, string Value)> parameters) =>
        path + "?" + string.Join("&", parameters.Select(p => FormEncode(p.Name) + "=" + FormEncode(p.Value)));

    /// <summary>JustAuth UrlBuilder#build()：按添加顺序拼接，空值输出为 key=，不编码。</summary>
    internal static string BuildUrl(string baseUrl, IEnumerable<(string Name, string Value)> parameters) =>
        baseUrl + (baseUrl.Contains('?', StringComparison.Ordinal) ? "&" : "?") + string.Join("&", parameters.Select(p => p.Name + "=" + p.Value));

    /// <summary>AuthDefaultRequest#authorize 加 scope。</summary>
    private static string DefaultAuthorize(string baseUrl, string clientId, string redirect, string state, string scope) =>
        BuildUrl(BuildUrl(baseUrl, [("response_type", "code"), ("client_id", clientId), ("redirect_uri", redirect), ("state", state)]),
            [("scope", scope)]);

    /// <summary>平台返回的错误：只给本地文案与平台错误码；错误码只保留由字母、数字与 <c>. _ -</c> 组成且不超过 64 的。</summary>
    internal static string PlatformError(string? code) =>
        code is { Length: > 0 and <= PlatformCodeMaxChars } && code.All(ch => ch is >= 'a' and <= 'z' or >= 'A' and <= 'Z' or >= '0' and <= '9'
            or '.' or '_' or '-')
            ? "社交平台返回错误（错误码 " + code + "）"
            : "社交平台返回错误";
}
