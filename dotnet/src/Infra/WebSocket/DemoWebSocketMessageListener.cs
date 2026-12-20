using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Security;
using Yudao.Framework.Web.Json;
using Yudao.Framework.WebSocket;

namespace Yudao.Module.Infra.WebSocket;

/// <summary>
/// WebSocket 示例（DemoWebSocketMessageListener）：demo-message-send 的 content 按 DemoSendMessage（toUserId、text）解析，有 toUserId 时
/// 单发给这个管理员，否则群发给全部管理员，都限定在发送者会话的租户内（Java 在会话租户下执行监听）。content 为空时 Java 取到 null 后
/// 空指针，这里只记日志。
/// </summary>
internal sealed partial class DemoWebSocketMessageListener(WebSocketMessageSender sender, AppClock clock,
    ILogger<DemoWebSocketMessageListener> logger) : IWebSocketMessageListener
{
    private const string ReceiveType = "demo-message-receive";

    public string Type => "demo-message-send";

    public async Task OnMessageAsync(WebSocketSession session, string? content)
    {
        if (string.IsNullOrEmpty(content))
        {
            LogEmpty(logger, session.Id);
            return;
        }
        DemoSendMessage? message;
        try
        {
            message = (DemoSendMessage?)JavaJsonBody.Read(typeof(DemoSendMessage), System.Text.Encoding.UTF8.GetBytes(content), clock.TimeZone);
        }
#pragma warning disable CA1031 // 消息格式错误只记日志，连接保持（Java 的 JsonWebSocketMessageHandler 捕获全部异常）
        catch (Exception exception)
#pragma warning restore CA1031
        {
            LogParseFailed(logger, session.Id, SafeExceptionText.Of(exception));
            return;
        }
        if (message is null)
        {
            LogEmpty(logger, session.Id);
            return;
        }
        var receive = new DemoReceiveMessage { FromUserId = session.UserId, Text = message.Text, Single = message.ToUserId is not null };
        if (message.ToUserId is { } toUserId)
        {
            await sender.SendObjectAsync(session.TenantId, SecurityConstants.UserTypeAdmin, toUserId, ReceiveType, receive).ConfigureAwait(false);
            return;
        }
        await sender.SendObjectToUserTypeAsync(session.TenantId, SecurityConstants.UserTypeAdmin, ReceiveType, receive).ConfigureAwait(false);
    }

    [LoggerMessage(Level = LogLevel.Error, Message = "WebSocket 演示消息内容为空 session={Session}")]
    private static partial void LogEmpty(ILogger logger, string session);

    [LoggerMessage(Level = LogLevel.Error, Message = "WebSocket 演示消息解析失败 session={Session} error={Error}")]
    private static partial void LogParseFailed(ILogger logger, string session, string error);
}

internal sealed class DemoSendMessage
{
    public long? ToUserId { get; set; }

    public string? Text { get; set; }
}

/// <summary>示例：server -> client 同步消息（DemoReceiveMessage），字段顺序 fromUserId、text、single。</summary>
internal sealed class DemoReceiveMessage
{
    public long? FromUserId { get; set; }

    public string? Text { get; set; }

    public bool? Single { get; set; }
}
