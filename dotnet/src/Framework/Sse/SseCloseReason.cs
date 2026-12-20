namespace Yudao.Framework.Sse;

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
