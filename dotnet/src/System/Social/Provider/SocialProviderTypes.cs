using System.Text.Json.Nodes;
using System.Text.Json.Serialization;
using StackExchange.Redis;

namespace Yudao.Module.System.Social.Provider;

/// <summary>
/// 社交平台，对应 JustAuth 1.16 的 AuthDefaultSource（照 Go <c>internal/system/social/provider</c>）。
/// <list type="bullet">
/// <item>支持钉钉（新版 DINGTALK_V2）、企业微信扫码、微信公众号、微信小程序的授权码登录，以及 Gitee、微信开放平台、QQ、微博的授权地址
/// （这四个平台没有 yaml 的 ignore-check-redirect-uri，登录、绑定时回调地址为空，与 Java 一样报 Illegal redirect uri）。支付宝小程序不支持。</item>
/// <item>凭据只来自 system_social_client，不内置 yaml 里的示例密钥。</item>
/// </list>
/// </summary>
internal enum SocialSource
{
    Gitee = 1,
    DingTalkV2,
    WeChatEnterprise,
    WeChatMp,
    WeChatOpen,
    WeChatMiniProgram,
    Alipay,
    QQ,
    Weibo,
}

internal static class SocialSources
{
    public const int TypeGitee = 10;
    public const int TypeDingTalk = 20;
    public const int TypeWeChatEnterprise = 30;
    public const int TypeWeChatMp = 31;
    public const int TypeWeChatOpen = 32;
    public const int TypeWeChatMini = 34;
    public const int TypeAlipayMini = 40;
    public const int TypeQQ = 50;
    public const int TypeWeibo = 60;

    /// <summary>按社交平台类型（SocialTypeEnum）取平台，未知时为 null。</summary>
    public static SocialSource? Of(int socialType) => socialType switch
    {
        TypeGitee => SocialSource.Gitee,
        TypeDingTalk => SocialSource.DingTalkV2,
        TypeWeChatEnterprise => SocialSource.WeChatEnterprise,
        TypeWeChatMp => SocialSource.WeChatMp,
        TypeWeChatOpen => SocialSource.WeChatOpen,
        TypeWeChatMini => SocialSource.WeChatMiniProgram,
        TypeAlipayMini => SocialSource.Alipay,
        TypeQQ => SocialSource.QQ,
        TypeWeibo => SocialSource.Weibo,
        _ => null,
    };

    /// <summary>JustAuth 的 source 名，错误文案的后缀。</summary>
    public static string Name(this SocialSource source) => source switch
    {
        SocialSource.Gitee => "GITEE",
        SocialSource.DingTalkV2 => "DINGTALK_V2",
        SocialSource.WeChatEnterprise => "WECHAT_ENTERPRISE",
        SocialSource.WeChatMp => "WECHAT_MP",
        SocialSource.WeChatOpen => "WECHAT_OPEN",
        SocialSource.WeChatMiniProgram => "WECHAT_MINI_PROGRAM",
        SocialSource.Alipay => "ALIPAY",
        SocialSource.QQ => "QQ",
        SocialSource.Weibo => "WEIBO",
        _ => "UNKNOWN",
    };

    /// <summary>yaml 的 ignore-check-redirect-uri（小程序另由 Java AuthRequestFactory 强制打开）。</summary>
    public static bool IgnoreCheckRedirectUri(this SocialSource source) => source is SocialSource.DingTalkV2
        or SocialSource.WeChatEnterprise or SocialSource.WeChatMp or SocialSource.WeChatMiniProgram or SocialSource.Alipay;

    /// <summary>yaml 的 ignore-check-state。</summary>
    public static bool IgnoreCheckState(this SocialSource source) => source is SocialSource.WeChatMiniProgram or SocialSource.Alipay;
}

/// <summary>社交客户端的凭据（client_id、client_secret、agent_id、public_key）。含密钥，不要写进日志。</summary>
internal sealed record SocialCredentials(string ClientId, string ClientSecret, string AgentId = "", string PublicKey = "")
{
    /// <summary>Java buildAuthRequest：客户端编号、密钥非空白；企业微信还要 agentId，支付宝还要公钥。</summary>
    public bool Complete(SocialSource source)
    {
        var ok = !string.IsNullOrWhiteSpace(ClientId) && !string.IsNullOrWhiteSpace(ClientSecret);
        if (source == SocialSource.WeChatEnterprise)
        {
            ok = ok && !string.IsNullOrWhiteSpace(AgentId);
        }
        if (source == SocialSource.Alipay)
        {
            ok = ok && !string.IsNullOrWhiteSpace(PublicKey);
        }
        return ok;
    }

    public override string ToString() => "SocialCredentials(***)";
}

/// <summary>
/// 授权失败，对应 JustAuth 失败的 AuthResponse。Message 已带 <c> [SOURCE]</c> 后缀（JustAuth 带时）；Service 把 Message 作为
/// SOCIAL_USER_AUTH_FAILURE 的原因返回，Code 只用于日志。
/// </summary>
internal sealed class SocialAuthException(int code, string message) : Exception(message)
{
    /// <summary>JustAuth AuthResponseStatus 中用到的项。</summary>
    public const int StatusFailure = 5000;
    public const int StatusParameterIncomplete = 5002;
    public const int StatusUnidentifiedPlatform = 5005;
    public const int StatusIllegalRedirectUri = 5006;
    public const int StatusIllegalCode = 5008;
    public const int StatusIllegalState = 5009;

    public int Code { get; } = code;

    public static SocialAuthException Status(int code, string message, SocialSource source) => new(code, $"{message} [{source.Name()}]");

    /// <summary>对应 <c>new AuthException(errorMsg, source)</c>。</summary>
    public static SocialAuthException Failure(string message, SocialSource source) => new(StatusFailure, $"{message} [{source.Name()}]");
}

/// <summary>
/// 对应 JustAuth AuthToken。JSON 与 Jackson 一致：字段按声明顺序，null 也输出。含令牌，不要写进日志。
/// </summary>
internal sealed class SocialAuthToken
{
    [JsonPropertyName("accessToken")]
    public string? AccessToken { get; set; }

    [JsonPropertyName("expireIn")]
    public int ExpireIn { get; set; }

    [JsonPropertyName("refreshToken")]
    public string? RefreshToken { get; set; }

    [JsonPropertyName("refreshTokenExpireIn")]
    public int RefreshTokenExpireIn { get; set; }

    [JsonPropertyName("uid")]
    public string? Uid { get; set; }

    [JsonPropertyName("openId")]
    public string? OpenId { get; set; }

    [JsonPropertyName("accessCode")]
    public string? AccessCode { get; set; }

    [JsonPropertyName("unionId")]
    public string? UnionId { get; set; }

    [JsonPropertyName("scope")]
    public string? Scope { get; set; }

    [JsonPropertyName("tokenType")]
    public string? TokenType { get; set; }

    [JsonPropertyName("idToken")]
    public string? IdToken { get; set; }

    [JsonPropertyName("macAlgorithm")]
    public string? MacAlgorithm { get; set; }

    [JsonPropertyName("macKey")]
    public string? MacKey { get; set; }

    [JsonPropertyName("code")]
    public string? Code { get; set; }

    [JsonPropertyName("snapshotUser")]
    public bool SnapshotUser { get; set; }

    [JsonPropertyName("oauthToken")]
    public string? OauthToken { get; set; }

    [JsonPropertyName("oauthTokenSecret")]
    public string? OauthTokenSecret { get; set; }

    [JsonPropertyName("userId")]
    public string? UserId { get; set; }

    [JsonPropertyName("screenName")]
    public string? ScreenName { get; set; }

    [JsonPropertyName("oauthCallbackConfirmed")]
    public bool? OauthCallbackConfirmed { get; set; }

    [JsonPropertyName("username")]
    public string? Username { get; set; }

    [JsonPropertyName("corpId")]
    public string? CorpId { get; set; }

    public SocialAuthToken Clone() => (SocialAuthToken)MemberwiseClone();

    public override string ToString() => "SocialAuthToken(***)";
}

/// <summary>对应 JustAuth AuthUser 中保存到社交用户的项。含令牌，不要写进日志。</summary>
internal sealed class SocialAuthUser
{
    /// <summary>平台用户标识（openid），平台没给时为空串，Service 按 Java 报「未获取到用户标识」。</summary>
    public string Uuid { get; init; } = "";

    /// <summary>为 null 表示平台没给（保存时不更新）；小程序为空串。</summary>
    public string? Nickname { get; init; }

    public string? Avatar { get; init; }

    public SocialAuthToken Token { get; init; } = new();

    /// <summary>平台返回的用户数据；小程序为 null，保存为 null。</summary>
    public JsonNode? RawUserInfo { get; init; }
}

/// <summary>
/// 授权 state 的存取。绑定值为「租户:用户类型:平台:社交客户端编号」，<see cref="ConsumeAsync"/> 只在值与 binding 一致时删除并返回
/// true，不一致时既不通过也不消耗。
/// </summary>
internal interface ISocialStateStore
{
    Task SaveAsync(string state, string binding);

    Task<bool> ConsumeAsync(string state, string binding);
}

/// <summary>Redis 版 state 存储：<c>social_auth_state:{state}</c>，24 小时（yaml justauth.cache.prefix、timeout）。</summary>
internal sealed class RedisSocialStateStore(IConnectionMultiplexer redis) : ISocialStateStore
{
    public const string KeyPrefix = "social_auth_state:";

    public static readonly TimeSpan Ttl = TimeSpan.FromHours(24);

    /// <summary>原子比较并删除：并发的同一 state 只有一个请求取到。</summary>
    private const string ConsumeScript =
        "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end";

    public Task SaveAsync(string state, string binding) => redis.GetDatabase().StringSetAsync(KeyPrefix + state, binding, Ttl);

    public async Task<bool> ConsumeAsync(string state, string binding)
    {
        var result = await redis.GetDatabase().ScriptEvaluateAsync(ConsumeScript, [(RedisKey)(KeyPrefix + state)], [binding])
            .ConfigureAwait(false);
        return (long)result == 1;
    }
}
