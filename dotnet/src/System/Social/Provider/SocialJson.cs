using System.Globalization;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Yudao.Module.System.Social.Provider;

/// <summary>
/// 平台响应的读取与令牌、原始数据的脱敏，照 Go <c>provider/sanitize.go</c> 与 <c>client.go</c> 的 getString、getInt。
/// </summary>
internal static class SocialJson
{
    /// <summary>原始数据列（raw_token_info、raw_user_info）保存的最大字符数。</summary>
    public const int RawInfoMaxChars = 1024;

    public const string TruncatedJson = """{"truncated":true}""";

    /// <summary>不转义 &lt;、&gt;、&amp; 与非 ASCII（同 Jackson、Go 的 SetEscapeHTML(false)）。</summary>
    private static readonly JsonSerializerOptions Relaxed = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    /// <summary>令牌与原始数据里不保存、不返回的凭据字段（比较时忽略大小写与下划线，与 Go、Rust 同一张表）。</summary>
    private static readonly HashSet<string> CredentialKeys = new(StringComparer.Ordinal)
    {
        "accesstoken", "refreshtoken", "idtoken", "accesscode", "code", "oauthtoken", "oauthtokensecret", "sessionkey", "mackey",
        "userticket", "token", "secret",
    };

    internal static bool IsCredentialKey(string key) =>
        CredentialKeys.Contains(key.Replace("_", "", StringComparison.Ordinal).ToLowerInvariant());

    /// <summary>解析 JSON，数字保留原文；文本后有多余内容、重复键等不合法时返回 false。</summary>
    public static bool TryParse(ReadOnlySpan<byte> utf8, out JsonNode? value)
    {
        try
        {
            value = JsonNode.Parse(utf8);
            // 物化全部节点：重复键等错误在这里报出，而不是在之后访问时
            _ = Sorted(value);
            return true;
        }
        catch (Exception e) when (e is JsonException or ArgumentException or InvalidOperationException)
        {
            value = null;
            return false;
        }
    }

    public static bool TryParse(string text, out JsonNode? value) => TryParse(Encoding.UTF8.GetBytes(text), out value);

    /// <summary>紧凑 JSON，对象的键按序号字典序递归排序（同 Go map 的输出）。</summary>
    public static string Marshal(JsonNode? value) => value is null ? "null" : Sorted(value)!.ToJsonString(Relaxed);

    private static JsonNode? Sorted(JsonNode? node) => node switch
    {
        JsonObject obj => new JsonObject(obj.OrderBy(pair => pair.Key, StringComparer.Ordinal)
            .Select(pair => KeyValuePair.Create(pair.Key, Sorted(pair.Value)))),
        JsonArray array => new JsonArray([.. array.Select(Sorted)]),
        null => null,
        _ => node.DeepClone(),
    };

    /// <summary>递归删除凭据字段，原地修改。</summary>
    public static void Scrub(JsonNode? value)
    {
        switch (value)
        {
            case JsonObject obj:
                foreach (var key in obj.Select(pair => pair.Key).ToList())
                {
                    if (IsCredentialKey(key))
                    {
                        obj.Remove(key);
                    }
                    else
                    {
                        Scrub(obj[key]);
                    }
                }
                break;
            case JsonArray array:
                foreach (var item in array)
                {
                    Scrub(item);
                }
                break;
        }
    }

    /// <summary>超过列宽（<see cref="RawInfoMaxChars"/> 个字符）时返回 <c>{"truncated":true}</c>，不存截断后不合法的半个 JSON。</summary>
    public static string FitColumn(string text) => text.EnumerateRunes().Count() > RawInfoMaxChars ? TruncatedJson : text;

    /// <summary>
    /// 保存用的令牌 JSON（raw_token_info）：访问令牌、刷新令牌、idToken、accessCode、code、oauthToken(Secret)、macKey 置为 null，
    /// 字段按 Jackson 顺序且输出 null，超过列宽存 <c>{"truncated":true}</c>。
    /// </summary>
    public static string RawTokenJson(SocialAuthToken token)
    {
        var copy = token.Clone();
        copy.AccessToken = null;
        copy.RefreshToken = null;
        copy.IdToken = null;
        copy.AccessCode = null;
        copy.Code = null;
        copy.OauthToken = null;
        copy.OauthTokenSecret = null;
        copy.MacKey = null;
        return FitColumn(JsonSerializer.Serialize(copy, Relaxed));
    }

    /// <summary>令牌按声明顺序序列化（不脱敏），供公众号 snsapi_base 时作为原始数据。</summary>
    public static JsonObject TokenObject(SocialAuthToken token) =>
        JsonSerializer.SerializeToNode(token, Relaxed)!.AsObject();

    /// <summary>
    /// 保存用的用户数据 JSON（raw_user_info）：递归删除凭据字段，键按字典序，null 为 <c>null</c>，超过列宽存
    /// <c>{"truncated":true}</c>。不修改入参。
    /// </summary>
    public static string RawUserInfoJson(JsonNode? value)
    {
        var copy = value?.DeepClone();
        Scrub(copy);
        return FitColumn(Marshal(copy));
    }

    /// <summary>返回给管理端的原始数据：是合法 JSON 时去掉凭据字段，否则为 null（库里可能有 Java 写入的完整令牌）。</summary>
    public static string? ScrubJson(string? text)
    {
        if (text is null || !TryParse(text, out var value))
        {
            return null;
        }
        Scrub(value);
        return Marshal(value);
    }

    /// <summary>对应 fastjson getString：字符串原样，其它标量转文本，对象与数组为 JSON 文本，null 与缺失为 null。</summary>
    public static string? GetString(JsonObject obj, string key)
    {
        var node = obj[key];
        if (node is null)
        {
            return null;
        }
        return node.GetValueKind() switch
        {
            JsonValueKind.String => node.GetValue<string>(),
            JsonValueKind.True => "true",
            JsonValueKind.False => "false",
            JsonValueKind.Number => node.ToJsonString(),
            JsonValueKind.Null or JsonValueKind.Undefined => null,
            _ => Marshal(node),
        };
    }

    /// <summary>对应 fastjson getIntValue：数字取整数部分（超出 long 饱和后截成 int，同 Go），数字文本解析，其它为 0。</summary>
    public static int GetInt(JsonObject obj, string key)
    {
        var node = obj[key];
        if (node is null)
        {
            return 0;
        }
        switch (node.GetValueKind())
        {
            case JsonValueKind.Number:
                var raw = node.ToJsonString();
                if (long.TryParse(raw, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var whole))
                {
                    return unchecked((int)whole);
                }
                if (!double.TryParse(raw, NumberStyles.Float, CultureInfo.InvariantCulture, out var f) || double.IsNaN(f))
                {
                    return 0;
                }
                var wide = f >= long.MaxValue ? long.MaxValue : f <= long.MinValue ? long.MinValue : (long)f;
                return unchecked((int)wide);
            case JsonValueKind.String:
                return int.TryParse(node.GetValue<string>().Trim(), NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var parsed)
                    ? parsed
                    : 0;
            default:
                return 0;
        }
    }

    public static bool Has(JsonObject obj, string key) => obj.ContainsKey(key);
}
