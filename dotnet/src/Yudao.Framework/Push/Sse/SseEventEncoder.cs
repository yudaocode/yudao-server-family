using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Yudao.Framework.Push.Sse;

/// <summary>
/// SseCloseReasonEnum：关闭事件里的原因、是否建议重连与说明。
/// </summary>
public sealed record SseCloseReason(string Name, bool Reconnect, string Description)
{
    /// <summary>同一用户、同一 clientId 的新连接顶替旧连接。</summary>
    public static readonly SseCloseReason Replaced = new("REPLACED", false, "同一客户端重新连接，旧连接被替换");

    /// <summary>客户端调用 /close 主动关闭。</summary>
    public static readonly SseCloseReason ClientClose = new("CLIENT_CLOSE", false, "客户端主动关闭");

    /// <summary>服务停机。</summary>
    public static readonly SseCloseReason Shutdown = new("SHUTDOWN", true, "服务端停机，请重连其它节点");

    /// <summary>连接时的访问令牌已过期。</summary>
    public static readonly SseCloseReason TokenInvalid = new("TOKEN_INVALID", false, "访问令牌已失效，请重新登录");
}

/// <summary>
/// SseEventEncoder。帧的写法与 Spring 6.2.19 SseEmitter.SseEventBuilderImpl 一致：字段依次写成 <c>名称:值\n</c>，注释为 <c>:文本\n</c>，
/// 末尾再加一个 <c>\n</c>。data 都是单行 JSON（字符串里的换行已转义），所以只有一行 <c>data:</c>。
/// </summary>
internal static class SseEventEncoder
{
    private const string EventConnected = "connected";
    private const string EventClose = "close";
    private const string EventDefault = "message";

    /// <summary>
    /// encodeMessage：event 为去掉 CR/LF 后的消息类型（hutool 空白时为 message），id 为事件编号，data 为 {type, content, eventId, timestamp}。
    /// </summary>
    public static byte[] EncodeMessage(SseMessage message, JsonSerializerOptions json)
    {
        var data = JsonSerializer.Serialize(new MessageData(message.MessageType, message.Content, message.EventId, message.Timestamp), json);
        var name = EventDefault;
        if (message.MessageType is { } type && SanitizeField(type) is var sanitized && !IsBlank(sanitized))
        {
            name = sanitized;
        }
        var builder = new StringBuilder();
        builder.Append("event:").Append(name).Append('\n');
        if (SanitizeField(message.EventId) is { Length: > 0 } id)
        {
            builder.Append("id:").Append(id).Append('\n');
        }
        builder.Append("data:").Append(data).Append("\n\n");
        return Encoding.UTF8.GetBytes(builder.ToString());
    }

    /// <summary>encodeConnected：先写 retry，再写 connected 事件，data 为 {connectionId, heartbeatInterval, retryInterval, serverTime}（毫秒）。</summary>
    public static byte[] EncodeConnected(string connectionId, long heartbeatMillis, long retryMillis, long serverTime, JsonSerializerOptions json)
    {
        var data = JsonSerializer.Serialize(new ConnectedData(connectionId, heartbeatMillis, retryMillis, serverTime), json);
        return Encoding.UTF8.GetBytes(
            "retry:" + retryMillis.ToString(CultureInfo.InvariantCulture) + "\nevent:" + EventConnected + "\ndata:" + data + "\n\n");
    }

    /// <summary>encodeClose：data 为 {reason, reconnect, message}。</summary>
    public static byte[] EncodeClose(SseCloseReason reason, JsonSerializerOptions json)
    {
        var data = JsonSerializer.Serialize(new CloseData(reason.Name, reason.Reconnect, reason.Description), json);
        return Encoding.UTF8.GetBytes("event:" + EventClose + "\ndata:" + data + "\n\n");
    }

    /// <summary>encodeHeartbeat：注释行 <c>:ping {毫秒}</c>。</summary>
    public static byte[] EncodeHeartbeat(long now) => Encoding.UTF8.GetBytes(":ping " + now.ToString(CultureInfo.InvariantCulture) + "\n\n");

    /// <summary>去掉 CR、LF（sanitizeField）。</summary>
    internal static string SanitizeField(string value) => value.Replace("\r", "", StringComparison.Ordinal).Replace("\n", "", StringComparison.Ordinal);

    /// <summary>hutool StrUtil#isBlank：全部是 CharUtil#isBlankChar 的字符（含空串）。</summary>
    internal static bool IsBlank(string value)
    {
        foreach (var rune in value.EnumerateRunes())
        {
            if (!IsBlankChar(rune.Value))
            {
                return false;
            }
        }
        return true;
    }

    /// <summary>hutool CharUtil#isBlankChar：Character#isWhitespace 或 isSpaceChar，另加几个不可见字符。</summary>
    private static bool IsBlankChar(int c)
    {
        if (c is >= '\t' and <= '\r' or >= 0x1c and <= 0x1f)
        {
            return true;
        }
        if (c is 0xfeff or 0x202a or 0x0000 or 0x3164 or 0x2800 or 0x180e)
        {
            return true;
        }
        var category = CharUnicodeInfo.GetUnicodeCategory(c);
        return category is UnicodeCategory.SpaceSeparator or UnicodeCategory.LineSeparator or UnicodeCategory.ParagraphSeparator;
    }

    // 属性顺序即 Jackson 的输出顺序；毫秒用 long，按 JSON 数值输出
    private sealed record MessageData(
        [property: JsonPropertyName("type")] string? Type,
        [property: JsonPropertyName("content")] string? Content,
        [property: JsonPropertyName("eventId")] string EventId,
        [property: JsonPropertyName("timestamp")] long Timestamp);

    private sealed record ConnectedData(
        [property: JsonPropertyName("connectionId")] string ConnectionId,
        [property: JsonPropertyName("heartbeatInterval")] long HeartbeatInterval,
        [property: JsonPropertyName("retryInterval")] long RetryInterval,
        [property: JsonPropertyName("serverTime")] long ServerTime);

    private sealed record CloseData(
        [property: JsonPropertyName("reason")] string Reason,
        [property: JsonPropertyName("reconnect")] bool Reconnect,
        [property: JsonPropertyName("message")] string Message);
}

/// <summary>
/// SseMessage：投递目标（连接，或用户类型加可选的用户编号）、租户与消息。
/// </summary>
internal sealed record SseMessage(
    string? ConnectionId,
    int? UserType,
    long? UserId,
    string? MessageType,
    string? Content,
    string EventId,
    long? TenantId,
    long Timestamp);
