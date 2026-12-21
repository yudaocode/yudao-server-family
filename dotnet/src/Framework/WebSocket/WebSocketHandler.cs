using System.Globalization;
using System.Net.WebSockets;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Framework.Web.Json;

namespace Yudao.Framework.WebSocket;

/// <summary>
/// 按消息类型处理客户端发来的消息（WebSocketMessageListener）。content 是信封里的 content 原文，为 null 或空串时 Java 解析得到 null。
/// </summary>
public interface IWebSocketMessageListener
{
    string Type { get; }

    Task OnMessageAsync(WebSocketSession session, string? content);
}

/// <summary>
/// <c>/infra/ws</c> 的握手与消息处理（WebSocketHttpRequestHandler、LoginUserHandshakeInterceptor、WebSocketSessionHandlerDecorator、
/// JsonWebSocketMessageHandler）。同一类型有多个监听时后登记的生效（Java 按类型放进 HashMap）。
/// </summary>
public sealed partial class WebSocketHandler
{
    /// <summary>连接地址（yudao.websocket.path），不在 /admin-api 下，不过租户守卫。</summary>
    public const string Path = "/infra/ws";

    /// <summary>同一用户、同一 clientId、同一租户的新连接替换旧连接时，旧连接的关闭码（WebSocketSessionHandlerDecorator.CLOSE_STATUS_REPLACED）。</summary>
    public const int CloseReplaced = 4001;

    /// <summary>客户端编号参数（WebSocketFrameworkUtils.PARAMETER_CLIENT_ID）。</summary>
    private const string ClientIdParameter = "clientId";

    /// <summary>
    /// 文本消息的上限：Tomcat 的 maxTextMessageBufferSize 默认 8192 个字符（UTF-16 码元），Spring 的 TextWebSocketHandler 不支持分片消息，
    /// 超出时 Tomcat 以 1009 关闭。
    /// </summary>
    private const int MaxTextChars = 8192;

    /// <summary>读取的字节上限：之内的文本按解码后的 UTF-16 码元数判断（8192 个码元最多 24576 字节），超出这个字节数时以 1009 关闭、不带原因。</summary>
    private const int MaxMessageBytes = 64 * 1024;

    /// <summary>Tomcat 支持的协议版本（AbstractHandshakeHandler#getSupportedVersions）。</summary>
    private const string SupportedVersion = "13";

    // Tomcat 10.1.55 LocalStrings 里的关闭原因
    private const string ReasonTextTooBig =
        "The decoded text message was too big for the output buffer and the endpoint does not support partial messages";

    private const string ReasonBinaryRefuse = "Binary messages not supported";

    private readonly WebSocketSessionManager _manager;
    private readonly Dictionary<string, IWebSocketMessageListener> _listeners = new(StringComparer.Ordinal);
    private readonly ILogger<WebSocketHandler> _logger;
    private long _nextId;
    private int _stopping;

    public WebSocketHandler(WebSocketSessionManager manager, IEnumerable<IWebSocketMessageListener> listeners, ILogger<WebSocketHandler> logger,
        IHostApplicationLifetime lifetime)
    {
        _manager = manager;
        _logger = logger;
        foreach (var listener in listeners)
        {
            _listeners[listener.Type] = listener;
        }
        lifetime.ApplicationStopping.Register(Shutdown);
    }

    [GeneratedRegex("^[A-Za-z0-9_-]{1,64}$")]
    private static partial Regex ClientIdPattern();

    /// <summary>
    /// 依 Java 的顺序处理握手：LoginUserHandshakeInterceptor 取不到登录用户时不升级（拦截器返回 false，响应 200、无响应体）；之后按
    /// Spring 6.2.19 AbstractHandshakeHandler#doHandshake 校验方法、Upgrade、Connection、Sec-WebSocket-Key 与版本。这些响应不带 Content-Type。
    /// 升级后一直读到连接关闭。
    /// </summary>
    public async Task HandleAsync(HttpContext context)
    {
        var user = context.GetLoginUser();
        var request = context.Request;
        var response = context.Response;
        if (user is null)
        {
            await WriteStatusAsync(response, StatusCodes.Status200OK, "").ConfigureAwait(false);
            return;
        }
        if (!HttpMethods.IsGet(request.Method))
        {
            // Set.of(GET, CONNECT) 的迭代顺序随 JVM 而定，这里固定为 GET,CONNECT
            response.Headers.Allow = "GET,CONNECT";
            await WriteStatusAsync(response, StatusCodes.Status405MethodNotAllowed, "").ConfigureAwait(false);
            return;
        }
        if (!string.Equals(FirstValue(request.Headers.Upgrade), "WebSocket", StringComparison.OrdinalIgnoreCase))
        {
            await WriteStatusAsync(response, StatusCodes.Status400BadRequest, "Can \"Upgrade\" only to \"WebSocket\".").ConfigureAwait(false);
            return;
        }
        if (!ConnectionUpgrade(request.Headers.Connection))
        {
            await WriteStatusAsync(response, StatusCodes.Status400BadRequest, "\"Connection\" must be \"upgrade\".").ConfigureAwait(false);
            return;
        }
        if (request.Headers.SecWebSocketKey.Count == 0)
        {
            await WriteStatusAsync(response, StatusCodes.Status400BadRequest, "").ConfigureAwait(false);
            return;
        }
        if (FirstValue(request.Headers.SecWebSocketVersion) != SupportedVersion)
        {
            response.Headers.SecWebSocketVersion = SupportedVersion;
            await WriteStatusAsync(response, StatusCodes.Status426UpgradeRequired, "").ConfigureAwait(false);
            return;
        }
        // Spring 已校验过的条件之外，ASP.NET 只会因 Sec-WebSocket-Key 不是 16 字节的 Base64 拒绝（Tomcat 不校验），这时同样只回状态码
        if (!context.WebSockets.IsWebSocketRequest)
        {
            await WriteStatusAsync(response, StatusCodes.Status400BadRequest, "").ConfigureAwait(false);
            return;
        }
        var clientIdValue = await ServletParameters.GetAsync(context, ClientIdParameter).ConfigureAwait(false);
        var clientId = clientIdValue is not null && ClientIdPattern().IsMatch(clientIdValue) ? clientIdValue : null;
        // allowedOriginPatterns("*")：任何来源都可以连接；Tomcat 支持 permessage-deflate，客户端请求时协商；不主动发 ping（Tomcat 不发）
        var socket = await context.WebSockets.AcceptWebSocketAsync(new WebSocketAcceptContext
        {
            DangerousEnableCompression = true,
            KeepAliveInterval = TimeSpan.Zero,
        }).ConfigureAwait(false);
        var id = (Interlocked.Increment(ref _nextId) - 1).ToString("x", CultureInfo.InvariantCulture);
        var token = await context.ObtainAuthorizationAsync().ConfigureAwait(false);
        var session = new WebSocketSession(id, socket, user with { VisitTenantId = null }, clientId, token);
        try
        {
            await CloseReplacedAsync(session).ConfigureAwait(false);
            _manager.Add(session);
            if (Volatile.Read(ref _stopping) == 1)
            {
                await session.CloseAsync((int)WebSocketCloseStatus.EndpointUnavailable, "").ConfigureAwait(false);
            }
            await ReadLoopAsync(session).ConfigureAwait(false);
        }
        finally
        {
            _manager.Remove(session);
            socket.Dispose();
            session.Dispose();
        }
    }

    /// <summary>
    /// 停止服务时向全部会话发 1001。之后读循环在对端回关闭帧或等待超时后结束，Kestrel 的优雅停机等这些请求结束。
    /// </summary>
    private void Shutdown()
    {
        Volatile.Write(ref _stopping, 1);
        foreach (var session in _manager.All())
        {
            _ = session.CloseAsync((int)WebSocketCloseStatus.EndpointUnavailable, "");
        }
    }

    /// <summary>同一用户、同一 clientId、同一租户的旧会话先移除，再以 4001 REPLACED 关闭。</summary>
    private async Task CloseReplacedAsync(WebSocketSession session)
    {
        if (session.ClientId is null)
        {
            return;
        }
        foreach (var old in _manager.UserSessions(session.UserType, session.UserId))
        {
            if (old.ClientId != session.ClientId || old.TenantId != session.TenantId)
            {
                continue;
            }
            _manager.Remove(old);
            await old.CloseAsync(CloseReplaced, "REPLACED").ConfigureAwait(false);
        }
    }

    private async Task ReadLoopAsync(WebSocketSession session)
    {
        var socket = session.Socket;
        var buffer = new byte[16 * 1024];
        using var message = new MemoryStream();
        var oversized = false;
        while (true)
        {
            ValueWebSocketReceiveResult result;
            try
            {
                result = await socket.ReceiveAsync(buffer.AsMemory(), session.ReadAbort).ConfigureAwait(false);
            }
            catch (Exception exception) when (exception is WebSocketException or OperationCanceledException or ObjectDisposedException
                or IOException or InvalidOperationException)
            {
                // 对端断开、关闭等待超时、无效 UTF-8（ManagedWebSocket 以 1007 关闭）
                if (_logger.IsEnabled(LogLevel.Debug))
                {
                    var error = SafeExceptionText.Of(exception);
                    LogDisconnected(_logger, session.Id, error);
                }
                return;
            }
            if (result.MessageType == WebSocketMessageType.Close)
            {
                if (socket.State == WebSocketState.CloseReceived)
                {
                    // 对端先发关闭帧：照原状态码回一个关闭帧
                    await session.CloseAsync((int)(socket.CloseStatus ?? WebSocketCloseStatus.NormalClosure), "").ConfigureAwait(false);
                }
                return;
            }
            if (session.IsClosing)
            {
                continue;
            }
            if (!oversized)
            {
                if (message.Length + result.Count > MaxMessageBytes)
                {
                    oversized = true;
                    message.SetLength(0);
                    await session.CloseAsync((int)WebSocketCloseStatus.MessageTooBig, "").ConfigureAwait(false);
                    continue;
                }
                await message.WriteAsync(buffer.AsMemory(0, result.Count)).ConfigureAwait(false);
            }
            if (!result.EndOfMessage)
            {
                continue;
            }
            var data = message.ToArray();
            message.SetLength(0);
            if (result.MessageType == WebSocketMessageType.Binary)
            {
                // TextWebSocketHandler#handleBinaryMessage
                await session.CloseAsync((int)WebSocketCloseStatus.InvalidMessageType, ReasonBinaryRefuse).ConfigureAwait(false);
                continue;
            }
            if (Encoding.UTF8.GetCharCount(data) > MaxTextChars)
            {
                await session.CloseAsync((int)WebSocketCloseStatus.MessageTooBig, ReasonTextTooBig).ConfigureAwait(false);
                continue;
            }
            await HandleTextAsync(session, data).ConfigureAwait(false);
        }
    }

    /// <summary>
    /// JsonWebSocketMessageHandler#handleTextMessage：空消息跳过；<c>ping</c> 回 <c>pong</c>；其余按 {type, content}（Jackson 规则）解析后交给
    /// 对应类型的监听。解析失败、类型为空、没有监听、监听抛异常都只记日志，连接保持、不回包。
    /// </summary>
    private async Task HandleTextAsync(WebSocketSession session, byte[] data)
    {
        if (data.Length == 0)
        {
            return;
        }
        if (data.AsSpan().SequenceEqual("ping"u8))
        {
            if (!await session.SendTextAsync("pong").ConfigureAwait(false))
            {
                LogPongFailed(_logger, session.Id);
            }
            return;
        }
        WebSocketEnvelope envelope;
        try
        {
            envelope = (WebSocketEnvelope)JsonBody.Read(typeof(WebSocketEnvelope), data);
        }
#pragma warning disable CA1031 // 客户端消息格式不对只记日志，连接保持（JsonWebSocketMessageHandler 捕获全部异常）
        catch (Exception exception)
#pragma warning restore CA1031
        {
            LogParseFailed(_logger, session.Id, SafeExceptionText.Of(exception));
            return;
        }
        if (string.IsNullOrEmpty(envelope.Type))
        {
            LogTypeEmpty(_logger, session.Id);
            return;
        }
        if (!_listeners.TryGetValue(envelope.Type, out var listener))
        {
            LogNoListener(_logger, session.Id, envelope.Type);
            return;
        }
        try
        {
            await listener.OnMessageAsync(session, envelope.Content).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 监听的异常只记日志，连接保持
        catch (Exception exception)
#pragma warning restore CA1031
        {
            LogListenerFailed(_logger, session.Id, envelope.Type, SafeExceptionText.Of(exception));
        }
    }

    /// <summary>HttpHeaders#getConnection 按逗号拆分、去空白后，含 <c>Upgrade</c> 或 <c>upgrade</c>（区分大小写）。</summary>
    internal static bool ConnectionUpgrade(IEnumerable<string?> values) =>
        values.SelectMany(value => (value ?? "").Split(',')).Select(token => token.Trim()).Any(token => token is "Upgrade" or "upgrade");

    private static string? FirstValue(Microsoft.Extensions.Primitives.StringValues values) => values.Count == 0 ? null : values[0];

    /// <summary>
    /// 只写状态码与可选的纯文本（Spring 直接写响应体，不设 Content-Type）。显式写 Content-Length：E2E 实测请求带
    /// <c>Connection: Upgrade</c>、<c>Upgrade: h2c</c> 时，不写长度的响应在按 Content-Length 读取的客户端上是空响应体。
    /// </summary>
    private static async Task WriteStatusAsync(HttpResponse response, int status, string body)
    {
        var bytes = Encoding.UTF8.GetBytes(body);
        response.StatusCode = status;
        response.ContentType = null;
        response.ContentLength = bytes.Length;
        if (bytes.Length > 0)
        {
            await response.Body.WriteAsync(bytes).ConfigureAwait(false);
        }
    }

    [LoggerMessage(Level = LogLevel.Debug, Message = "WebSocket 连接断开 session={Session} error={Error}")]
    private static partial void LogDisconnected(ILogger logger, string session, string error);

    [LoggerMessage(Level = LogLevel.Error, Message = "WebSocket 回复 pong 失败 session={Session}")]
    private static partial void LogPongFailed(ILogger logger, string session);

    [LoggerMessage(Level = LogLevel.Error, Message = "WebSocket 消息解析失败 session={Session} error={Error}")]
    private static partial void LogParseFailed(ILogger logger, string session, string error);

    [LoggerMessage(Level = LogLevel.Error, Message = "WebSocket 消息类型为空 session={Session}")]
    private static partial void LogTypeEmpty(ILogger logger, string session);

    [LoggerMessage(Level = LogLevel.Error, Message = "WebSocket 消息没有对应的监听 session={Session} type={Type}")]
    private static partial void LogNoListener(ILogger logger, string session, string type);

    [LoggerMessage(Level = LogLevel.Error, Message = "WebSocket 消息处理异常 session={Session} type={Type} error={Error}")]
    private static partial void LogListenerFailed(ILogger logger, string session, string type, string error);
}
