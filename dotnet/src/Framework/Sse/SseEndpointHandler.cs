using System.Text.RegularExpressions;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.Features;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Security;
using Yudao.Framework.Web;

namespace Yudao.Framework.Sse;

/// <summary>
/// <c>/infra/sse/connect</c>、<c>/infra/sse/close</c>（framework.sse 的 SseController）。两条路由都要求登录，不过租户守卫；
/// 租户与用户类型只取自登录用户。只在 yudao.sse.enable=true 时注册。
/// </summary>
public sealed partial class SseEndpointHandler
{
    private readonly SseSessionManager _manager;
    private readonly SseOptions _options;
    private readonly AppClock _clock;
    private readonly ILogger<SseEndpointHandler> _logger;

    internal SseEndpointHandler(SseSessionManager manager, SseOptions options, AppClock clock, ILogger<SseEndpointHandler> logger)
    {
        _manager = manager;
        _options = options;
        _clock = clock;
        _logger = logger;
    }

    [GeneratedRegex("^[A-Za-z0-9_-]{1,64}$")]
    private static partial Regex ClientIdPattern();

    /// <summary>
    /// SseController#connect：clientId 非空且不合法 400；停机中 503（都是空响应体）；否则先写 connected 事件，再保持连接直到被关闭、
    /// 客户端断开或连接超时。建立期间持有发送锁：注册之后投递的业务事件排在 connected 之后（Java 在响应返回前缓存早发的事件）。
    /// </summary>
    public async Task ConnectAsync(HttpContext context, string? clientId)
    {
        var response = context.Response;
        if (context.GetLoginUser() is not { } user)
        {
            WriteStatus(response, StatusCodes.Status401Unauthorized);
            return;
        }
        if (!string.IsNullOrEmpty(clientId) && !ClientIdPattern().IsMatch(clientId))
        {
            WriteStatus(response, StatusCodes.Status400BadRequest);
            return;
        }
        var connection = new SseConnection(user.TenantId, user.UserType, user.Id, string.IsNullOrEmpty(clientId) ? null : clientId,
            user.ExpiresTime, response, _options.SendTimeout, _clock.NowMillis())
        {
            Token = await context.ObtainAuthorizationAsync().ConfigureAwait(false),
        };
        await connection.LockAsync().ConfigureAwait(false);
        if (!await _manager.RegisterAsync(connection).ConfigureAwait(false))
        {
            connection.MarkClosed();
            connection.Complete();
            connection.Unlock();
            LogRejected(_logger, connection.UserKey, context.Request.Path.Value ?? "");
            WriteStatus(response, StatusCodes.Status503ServiceUnavailable);
            return;
        }
        bool written;
        try
        {
            response.StatusCode = StatusCodes.Status200OK;
            response.ContentType = "text/event-stream;charset=UTF-8";
            response.Headers.CacheControl = "no-cache, no-transform";
            response.Headers["X-Accel-Buffering"] = "no";
            if (HttpProtocol.IsHttp10(context.Request.Protocol) || HttpProtocol.IsHttp11(context.Request.Protocol))
            {
                response.Headers.Connection = "keep-alive";
            }
            context.Features.Get<IHttpResponseBodyFeature>()?.DisableBuffering();
            written = await connection.WriteAsync(SseEventEncoder.EncodeConnected(connection.Id, (long)_options.HeartbeatInterval.TotalMilliseconds,
                (long)_options.RetryInterval.TotalMilliseconds, _clock.NowMillis(), _manager.Json)).ConfigureAwait(false);
        }
        finally
        {
            connection.Unlock();
        }
        if (!written)
        {
            _manager.Abort(connection);
        }
        else if (_logger.IsEnabled(LogLevel.Information))
        {
            var lastEventId = context.Request.Headers["Last-Event-ID"].ToString();
            LogConnected(_logger, connection.Id, connection.UserKey, connection.ClientId, lastEventId);
        }
        await HoldAsync(context, connection).ConfigureAwait(false);
    }

    /// <summary>等到连接结束。客户端断开时由 RequestAborted 立即得知（Java 要等下一次写出失败）。</summary>
    private async Task HoldAsync(HttpContext context, SseConnection connection)
    {
        switch (await connection.WaitAsync(_options.EmitterTimeout, context.RequestAborted).ConfigureAwait(false))
        {
            case SseWaitResult.Aborted:
                connection.MarkClosed();
                _manager.Remove(connection);
                break;
            case SseWaitResult.TimedOut:
                // SseEmitter 超时：onTimeout 里 abort，不发 close 事件
                LogTimeout(_logger, connection.Id);
                _manager.Abort(connection);
                break;
            default:
                break;
        }
        // Action 返回后不能再写响应：等正在写出的发送结束，之后的发送都按已结束失败
        await connection.LockAsync().ConfigureAwait(false);
        connection.Complete();
        connection.Unlock();
    }

    /// <summary>
    /// SseController#close：连接不在本节点返回 false；不是自己的连接（租户、用户类型、用户编号任一不同）返回 403；否则发 close CLIENT_CLOSE 后返回 true。
    /// </summary>
    public async Task<CommonResult<bool>> CloseAsync(LoginUser user, string connectionId)
    {
        if (_manager.Get(connectionId) is not { } connection)
        {
            return CommonResult.Success(false);
        }
        if (connection.TenantId != user.TenantId || connection.UserType != user.UserType || connection.UserId != user.Id)
        {
            LogCloseOthers(_logger, user.TenantId, user.UserType, user.Id, connectionId);
            // CommonResult.error(FORBIDDEN)：经异常处理输出同样的 {code:403,data:null,msg}
            throw ServiceException.Of(GlobalErrorCodes.Forbidden);
        }
        await _manager.CloseAsync(connection, SseCloseReason.ClientClose).ConfigureAwait(false);
        return CommonResult.Success(true);
    }

    /// <summary>ResponseEntity.status(...).build()：只有状态码，没有响应体与 Content-Type。</summary>
    private static void WriteStatus(HttpResponse response, int status)
    {
        response.StatusCode = status;
        response.ContentType = null;
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "SSE 连接被拒绝，服务停机中 user={User} path={Path}")]
    private static partial void LogRejected(ILogger logger, string user, string path);

    [LoggerMessage(Level = LogLevel.Information, Message = "SSE 连接已建立 connection={Connection} user={User} clientId={ClientId} lastEventId={LastEventId}")]
    private static partial void LogConnected(ILogger logger, string connection, string user, string? clientId, string lastEventId);

    [LoggerMessage(Level = LogLevel.Debug, Message = "SSE 连接超时，等待客户端重连 connection={Connection}")]
    private static partial void LogTimeout(ILogger logger, string connection);

    [LoggerMessage(Level = LogLevel.Warning, Message = "尝试关闭他人的 SSE 连接 tenantId={TenantId} userType={UserType} userId={UserId} connection={Connection}")]
    private static partial void LogCloseOthers(ILogger logger, long tenantId, int userType, long userId, string connection);
}

/// <summary>
/// SseHeartbeatScheduler：按固定间隔（上一轮结束后再计时，scheduleWithFixedDelay）检查全部连接。停止服务时（ApplicationStopping，早于
/// Kestrel 等待在途请求）拒绝新连接并向全部连接发 close SHUTDOWN，这些长连接随之结束。
/// </summary>
internal sealed partial class SseHeartbeatService(
    SseSessionManager manager,
    SseOptions options,
    AppClock clock,
    IHostApplicationLifetime lifetime,
    ILogger<SseHeartbeatService> logger) : BackgroundService
{
    /// <summary>超过这么多个心跳周期没有成功写出，按僵尸连接移除。</summary>
    private const int ZombieHeartbeatTimes = 3;

    private Task _shutdown = Task.CompletedTask;

    public override Task StartAsync(CancellationToken cancellationToken)
    {
        lifetime.ApplicationStopping.Register(() => _shutdown = manager.ShutdownAsync());
        return base.StartAsync(cancellationToken);
    }

    public override async Task StopAsync(CancellationToken cancellationToken)
    {
        await base.StopAsync(cancellationToken).ConfigureAwait(false);
        await _shutdown.WaitAsync(cancellationToken).ConfigureAwait(false);
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                await Task.Delay(options.HeartbeatInterval, stoppingToken).ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                return;
            }
            await HeartbeatAsync().ConfigureAwait(false);
        }
    }

    /// <summary>
    /// SseHeartbeatScheduler#heartbeat：令牌已过期发 close TOKEN_INVALID；超过 3 个周期没有成功写出按僵尸连接移除；否则发心跳注释，写出失败移除。
    /// </summary>
    internal async Task HeartbeatAsync()
    {
        var nowMillis = clock.NowMillis();
        var now = clock.Now();
        foreach (var connection in manager.All())
        {
            try
            {
                await HeartbeatOneAsync(connection, now, nowMillis).ConfigureAwait(false);
            }
#pragma warning disable CA1031 // 单个连接的心跳异常只记日志，不影响其它连接
            catch (Exception exception)
#pragma warning restore CA1031
            {
                LogHeartbeatFailed(logger, connection.Id, SafeExceptionText.Of(exception));
            }
        }
    }

    private async Task HeartbeatOneAsync(SseConnection connection, DateTime now, long nowMillis)
    {
        if (now > connection.ExpiresTime)
        {
            await manager.CloseAsync(connection, SseCloseReason.TokenInvalid).ConfigureAwait(false);
            return;
        }
        if (nowMillis - connection.LastActive > (long)options.HeartbeatInterval.TotalMilliseconds * ZombieHeartbeatTimes)
        {
            LogZombie(logger, connection.Id);
            manager.Abort(connection);
            return;
        }
        if (await connection.SendAsync(SseEventEncoder.EncodeHeartbeat(nowMillis), options.SendTimeout, nowMillis).ConfigureAwait(false)
            == SseSendResult.Failed)
        {
            LogHeartbeatWriteFailed(logger, connection.Id);
            manager.Abort(connection);
        }
    }

    [LoggerMessage(Level = LogLevel.Error, Message = "SSE 心跳异常 connection={Connection} error={Error}")]
    private static partial void LogHeartbeatFailed(ILogger logger, string connection, string error);

    [LoggerMessage(Level = LogLevel.Warning, Message = "SSE 连接超过 3 个心跳周期未活跃，清理连接 connection={Connection}")]
    private static partial void LogZombie(ILogger logger, string connection);

    [LoggerMessage(Level = LogLevel.Information, Message = "SSE 心跳发送失败，移除连接 connection={Connection}")]
    private static partial void LogHeartbeatWriteFailed(ILogger logger, string connection);
}
