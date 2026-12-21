using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Sse;
using Yudao.Framework.WebSocket;

namespace Yudao.Framework.Security;

/// <summary>
/// 推送连接的凭据复核间隔：YUDAO_PUSH_RECHECK_INTERVAL（WebSocket 与 SSE，默认 25 秒）；WebSocket 另认
/// YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL（设置时优先，公共 E2E 的 ws_support 读它）。
/// </summary>
public sealed record PushRecheckOptions
{
    public TimeSpan WebSocketInterval { get; init; } = TimeSpan.FromSeconds(25);

    public TimeSpan SseInterval { get; init; } = TimeSpan.FromSeconds(25);
}

/// <summary>
/// 与 Java 的差异（家族做法，同 PHP 网关）：每隔复核间隔用建连时的令牌重新校验（<see cref="ISecurityBackend.CheckAccessTokenAsync"/>，
/// 访问令牌查不到时按刷新令牌），令牌失效（登出、过期、被删除）时 WebSocket 以 4401 <c>TOKEN_INVALID</c> 关闭、SSE 发 close
/// TOKEN_INVALID 后结束；复核时数据库或 Redis 故障只记警告、保留连接。Java 的 WebSocket 只在握手时认证，SSE 只在心跳时按建连时令牌的
/// 过期时间关闭。两种连接各自按间隔计时（上一轮结束后再计时），一轮内逐个复核；SSE 关闭时没有 SSE 连接管理器，只复核 WebSocket。
/// </summary>
internal sealed partial class PushCredentialRecheckService(
    ISecurityBackend backend,
    WebSocketSessionManager webSockets,
    IServiceProvider services,
    PushRecheckOptions options,
    ILogger<PushCredentialRecheckService> logger) : BackgroundService
{
    /// <summary>令牌失效时 WebSocket 的关闭码与原因。</summary>
    internal const int CloseTokenInvalid = 4401;

    internal const string ReasonTokenInvalid = "TOKEN_INVALID";

    protected override Task ExecuteAsync(CancellationToken stoppingToken)
    {
        var sse = services.GetService<SseSessionManager>();
        var loops = new List<Task> { LoopAsync(options.WebSocketInterval, RecheckWebSocketsAsync, stoppingToken) };
        if (sse is not null)
        {
            loops.Add(LoopAsync(options.SseInterval, token => RecheckSseAsync(sse, token), stoppingToken));
        }
        return Task.WhenAll(loops);
    }

    private static async Task LoopAsync(TimeSpan interval, Func<CancellationToken, Task> round, CancellationToken stoppingToken)
    {
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                await Task.Delay(interval, stoppingToken).ConfigureAwait(false);
                await round(stoppingToken).ConfigureAwait(false);
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
            {
                return;
            }
        }
    }

    /// <summary>复核一轮 WebSocket 会话；已在关闭中的跳过。</summary>
    internal async Task RecheckWebSocketsAsync(CancellationToken cancellationToken)
    {
        foreach (var session in webSockets.All())
        {
            if (session.IsClosing || await IsValidAsync(session.Token, session.Id, cancellationToken).ConfigureAwait(false))
            {
                continue;
            }
            LogInvalid(logger, "WebSocket", session.Id, session.UserId);
            webSockets.Remove(session);
            await session.CloseAsync(CloseTokenInvalid, ReasonTokenInvalid).ConfigureAwait(false);
        }
    }

    /// <summary>复核一轮 SSE 连接；没有记录令牌的（单测构造）跳过。</summary>
    internal async Task RecheckSseAsync(SseSessionManager sse, CancellationToken cancellationToken)
    {
        foreach (var connection in sse.All())
        {
            if (connection.Token.Length == 0 || await IsValidAsync(connection.Token, connection.Id, cancellationToken).ConfigureAwait(false))
            {
                continue;
            }
            LogInvalid(logger, "SSE", connection.Id, connection.UserId);
            await sse.CloseAsync(connection, SseCloseReason.TokenInvalid).ConfigureAwait(false);
        }
    }

    /// <summary>令牌仍有效，或复核出错（保留连接）时返回 true。</summary>
    private async Task<bool> IsValidAsync(string token, string connectionId, CancellationToken cancellationToken)
    {
        try
        {
            return await backend.CheckAccessTokenAsync(token, cancellationToken).ConfigureAwait(false) is not null;
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            throw;
        }
#pragma warning disable CA1031 // 复核故障（数据库、Redis）只记警告，保留连接
        catch (Exception exception)
#pragma warning restore CA1031
        {
            LogRecheckFailed(logger, connectionId, SafeExceptionText.Of(exception));
            return true;
        }
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "推送连接的令牌已失效，关闭连接 kind={Kind} connection={Connection} userId={UserId}")]
    private static partial void LogInvalid(ILogger logger, string kind, string connection, long userId);

    [LoggerMessage(Level = LogLevel.Warning, Message = "复核推送连接的令牌失败，保留连接 connection={Connection} error={Error}")]
    private static partial void LogRecheckFailed(ILogger logger, string connection, string error);
}
