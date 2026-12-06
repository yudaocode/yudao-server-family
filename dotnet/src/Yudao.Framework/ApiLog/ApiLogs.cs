using System.Text;
using System.Threading.Channels;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace Yudao.Framework.ApiLog;

/// <summary>
/// infra_api_access_log 的一行（ApiAccessLogCreateReqDTO）。
/// </summary>
public sealed record ApiAccessLogRecord
{
    /// <summary>spring.application.name。</summary>
    public const string DefaultApplicationName = "yudao-server";

    /// <summary>链路追踪编号：Java 没有接 SkyWalking 时为空串。</summary>
    public string TraceId { get; init; } = "";

    public long UserId { get; init; }

    public int UserType { get; init; }

    public string ApplicationName { get; init; } = DefaultApplicationName;

    public string RequestMethod { get; init; } = "";

    public string RequestUrl { get; init; } = "";

    /// <summary>为 null 时不写（@ApiAccessLog(requestEnable = false)），列为 NULL。</summary>
    public string? RequestParams { get; init; }

    public string UserIp { get; init; } = "";

    public string UserAgent { get; init; } = "";

    /// <summary>没有匹配到处理器时为 null（列为 NULL）。</summary>
    public string? OperateModule { get; init; }

    public string? OperateName { get; init; }

    /// <summary>没有匹配到处理器时为 null（列默认值 0）。</summary>
    public int? OperateType { get; init; }

    public DateTime BeginTime { get; init; }

    public DateTime EndTime { get; init; }

    public int Duration { get; init; }

    public int ResultCode { get; init; }

    public string ResultMsg { get; init; } = "";

    /// <summary>请求的租户编号（访问其它租户时为用户自己的租户），没有时为 0（列默认值）。</summary>
    public long TenantId { get; init; }
}

/// <summary>
/// infra_api_error_log 的一行（ApiErrorLogCreateReqDTO）。
/// </summary>
public sealed record ApiErrorLogRecord
{
    public string TraceId { get; init; } = "";

    public long UserId { get; init; }

    public int UserType { get; init; }

    public string ApplicationName { get; init; } = ApiAccessLogRecord.DefaultApplicationName;

    public string RequestMethod { get; init; } = "";

    public string RequestUrl { get; init; } = "";

    public string RequestParams { get; init; } = "";

    public string UserIp { get; init; } = "";

    public string UserAgent { get; init; } = "";

    public DateTime ExceptionTime { get; init; }

    public string ExceptionName { get; init; } = "";

    public string ExceptionMessage { get; init; } = "";

    public string ExceptionRootCauseMessage { get; init; } = "";

    public string ExceptionStackTrace { get; init; } = "";

    public string ExceptionClassName { get; init; } = "";

    public string ExceptionFileName { get; init; } = "";

    public string ExceptionMethodName { get; init; } = "";

    public int ExceptionLineNumber { get; init; }

    /// <summary>发生异常时的登录用户（写 creator、updater），匿名时为 null。</summary>
    public long? Operator { get; init; }

    /// <summary>当时的租户（访问其它租户时为访问的租户），没有时为 0。</summary>
    public long TenantId { get; init; }
}

/// <summary>
/// 写入 API 日志，由 Infra 的 API 日志服务实现（Java ApiAccessLogCommonApi、ApiErrorLogCommonApi 的 @Async 方法）。
/// 收到的记录已在入队前按服务层规则截断，原样写入。
/// </summary>
public interface IApiLogWriter
{
    Task CreateApiAccessLogAsync(ApiAccessLogRecord record, CancellationToken cancellationToken);

    Task CreateApiErrorLogAsync(ApiErrorLogRecord record, CancellationToken cancellationToken);
}

/// <summary>
/// 在请求之外写 API 日志：有界队列加固定数量的写入任务。Java 用 Spring 默认异步线程池（8 个核心线程、无界队列）；这里队列满时
/// 丢弃并记一条警告，避免日志写入拖垮请求（与 Go 一致）。写入失败只记应用日志，不影响请求。停止时等待队列写完。
/// </summary>
public sealed partial class ApiLogDispatcher : IHostedService
{
    private const int Workers = 8;
    private const int QueueCapacity = 10_000;

    /// <summary>队列满时的丢弃告警最多每 10 秒一条，带上这段时间丢弃的条数。</summary>
    private const long DropLogIntervalMillis = 10_000;

    private readonly IApiLogWriter _writer;
    private readonly ILogger<ApiLogDispatcher> _logger;
    private readonly Channel<Func<Task>> _queue;
    private readonly Task[] _workers;
    private long _dropped;
    private long _lastDropLog = -DropLogIntervalMillis;
    private volatile bool _stopping;

    public ApiLogDispatcher(IApiLogWriter writer, ILogger<ApiLogDispatcher> logger) : this(writer, logger, QueueCapacity, Workers)
    {
    }

    internal ApiLogDispatcher(IApiLogWriter writer, ILogger<ApiLogDispatcher> logger, int queueCapacity, int workers)
    {
        _writer = writer;
        _logger = logger;
        _queue = Channel.CreateBounded<Func<Task>>(new BoundedChannelOptions(queueCapacity) { FullMode = BoundedChannelFullMode.Wait });
        _workers = Enumerable.Range(0, workers).Select(_ => Task.Run(RunAsync)).ToArray();
    }

    /// <summary>yudao.access-log.enable（YUDAO_ACCESS_LOG_ENABLE，缺省开启）；错误日志没有开关。</summary>
    public bool AccessLogEnable { get; init; } = true;

    /// <summary>异步写访问日志（ApiAccessLogCommonApi#createApiAccessLogAsync）：入队的是已截断的记录。</summary>
    public void SubmitAccess(ApiAccessLogRecord record)
    {
        var bounded = ApiLogBounds.Bound(record);
        Submit("access", bounded.RequestUrl, async () =>
        {
            try
            {
                await _writer.CreateApiAccessLogAsync(bounded, CancellationToken.None).ConfigureAwait(false);
            }
#pragma warning disable CA1031 // 日志写入失败只记应用日志
            catch (Exception exception)
#pragma warning restore CA1031
            {
                LogWriteFailed(_logger, "access", bounded.RequestMethod, bounded.RequestUrl, SafeExceptionText.Of(exception));
            }
        });
    }

    /// <summary>异步写错误日志（ApiErrorLogCommonApi#createApiErrorLogAsync）：入队的是已截断的记录。</summary>
    public void SubmitError(ApiErrorLogRecord record)
    {
        var bounded = ApiLogBounds.Bound(record);
        Submit("error", bounded.RequestUrl, async () =>
        {
            try
            {
                await _writer.CreateApiErrorLogAsync(bounded, CancellationToken.None).ConfigureAwait(false);
            }
#pragma warning disable CA1031 // 日志写入失败只记应用日志
            catch (Exception exception)
#pragma warning restore CA1031
            {
                LogWriteFailed(_logger, "error", bounded.RequestMethod, bounded.RequestUrl, SafeExceptionText.Of(exception));
            }
        });
    }

    public Task StartAsync(CancellationToken cancellationToken) => Task.CompletedTask;

    /// <summary>停止接收新日志，等待队列写完或停止超时。</summary>
    public async Task StopAsync(CancellationToken cancellationToken)
    {
        _stopping = true;
        _queue.Writer.TryComplete();
        try
        {
            await Task.WhenAll(_workers).WaitAsync(cancellationToken).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            LogStopPending(_logger, _queue.Reader.Count);
        }
    }

    /// <summary>入队不等待：队列满时丢弃，告警按时间窗口限频；停止后提交的直接丢弃，不算队列满。</summary>
    private void Submit(string kind, string url, Func<Task> task)
    {
        if (_queue.Writer.TryWrite(task) || _stopping)
        {
            return;
        }
        Interlocked.Increment(ref _dropped);
        var now = Environment.TickCount64;
        var last = Interlocked.Read(ref _lastDropLog);
        if (now - last >= DropLogIntervalMillis && Interlocked.CompareExchange(ref _lastDropLog, now, last) == last)
        {
            LogQueueFull(_logger, Interlocked.Exchange(ref _dropped, 0), kind, url);
        }
    }

    private async Task RunAsync()
    {
        await foreach (var task in _queue.Reader.ReadAllAsync().ConfigureAwait(false))
        {
            await task().ConfigureAwait(false);
        }
    }

    /// <summary>写库失败只记安全摘要与调用栈：驱动消息可能回显这一行的列值（如唯一键冲突）。</summary>
    [LoggerMessage(Level = LogLevel.Error, Message = "写入 API 日志失败 kind={Kind} method={Method} url={Url} error={Error}")]
    private static partial void LogWriteFailed(ILogger logger, string kind, string method, string url, string error);

    [LoggerMessage(Level = LogLevel.Warning, Message = "API 日志写入队列已满，丢弃 {Dropped} 条 kind={Kind} url={Url}")]
    private static partial void LogQueueFull(ILogger logger, long dropped, string kind, string url);

    [LoggerMessage(Level = LogLevel.Warning, Message = "停止时 API 日志没有写完 pending={Pending}")]
    private static partial void LogStopPending(ILogger logger, int pending);
}

/// <summary>
/// 入队前的截断：服务层的 request_params 8000、result_msg 512（ApiAccessLogDO、ApiErrorLogDO 的常量，按 UTF-16 码元，超长时
/// 截到 max-3 再接 <c>...</c>）。请求方控制的列（request_method、request_url、user_ip、user_agent）直接截到列宽，保住这条审计
/// 记录（家族防御取舍：Java 与 Go 超宽时整行写库失败，请求方可借超长 X-Forwarded-For 规避留痕）。其余列（异常类型、位置、消息）
/// 换成落库结果相同的有界值（与 Go 一致）：超出列宽的部分只有 MySQL 空白时截掉，否则留前缀加第一个非空白字符，仍然超宽、写库失败。
/// </summary>
internal static class ApiLogBounds
{
    public const int RequestParamsMaxLength = 8000;
    public const int ResultMsgMaxLength = 512;
    private const int StackTraceMaxLength = 3000;

    private const int RequestMethodWidth = 16;
    private const int RequestUrlWidth = 255;
    private const int UserIpWidth = 50;
    private const int UserAgentWidth = 512;
    private const int ExceptionNameWidth = 128;
    private const int LocationWidth = 512;
    private const int TextColumnBytes = 65535;

    public static ApiAccessLogRecord Bound(ApiAccessLogRecord record) => record with
    {
        RequestParams = record.RequestParams is null ? null : MaxLength(record.RequestParams, RequestParamsMaxLength),
        ResultMsg = MaxLength(record.ResultMsg, ResultMsgMaxLength),
        RequestMethod = TruncateChars(record.RequestMethod, RequestMethodWidth),
        RequestUrl = TruncateChars(record.RequestUrl, RequestUrlWidth),
        UserIp = TruncateChars(record.UserIp, UserIpWidth),
        UserAgent = TruncateChars(record.UserAgent, UserAgentWidth),
    };

    public static ApiErrorLogRecord Bound(ApiErrorLogRecord record) => record with
    {
        RequestParams = MaxLength(record.RequestParams, RequestParamsMaxLength),
        RequestMethod = TruncateChars(record.RequestMethod, RequestMethodWidth),
        RequestUrl = TruncateChars(record.RequestUrl, RequestUrlWidth),
        UserIp = TruncateChars(record.UserIp, UserIpWidth),
        UserAgent = TruncateChars(record.UserAgent, UserAgentWidth),
        ExceptionName = BoundChars(record.ExceptionName, ExceptionNameWidth),
        ExceptionClassName = BoundChars(record.ExceptionClassName, LocationWidth),
        ExceptionFileName = BoundChars(record.ExceptionFileName, LocationWidth),
        ExceptionMethodName = BoundChars(record.ExceptionMethodName, LocationWidth),
        ExceptionMessage = BoundBytes(record.ExceptionMessage, TextColumnBytes),
        ExceptionRootCauseMessage = BoundBytes(record.ExceptionRootCauseMessage, TextColumnBytes),
        ExceptionStackTrace = SubPre(record.ExceptionStackTrace, StackTraceMaxLength),
    };

    /// <summary>
    /// yudao StrUtils#maxLength(str, max)（hutool StrUtil.maxLength(str, max-3)）：按 UTF-16 码元计数，超过 max-3 时取前 max-3
    /// 个码元再接 <c>...</c>。落单的代理项按 MySQL Connector/J 写入时的结果记为 <c>?</c>。
    /// </summary>
    public static string MaxLength(string text, int max)
    {
        var limit = max - 3;
        return text.Length <= limit ? text : JavaUtf16(text[..limit]) + "...";
    }

    /// <summary>hutool StrUtil#subPre：取前 n 个 UTF-16 码元（不加省略号）。</summary>
    public static string SubPre(string text, int n) => text.Length <= n ? text : JavaUtf16(text[..n]);

    /// <summary>落单的代理项换成 <c>?</c>（Java String#getBytes(UTF-8) 的替换字符）。</summary>
    public static string JavaUtf16(string text)
    {
        StringBuilder? builder = null;
        for (var i = 0; i < text.Length; i++)
        {
            var c = text[i];
            if (char.IsHighSurrogate(c) && i + 1 < text.Length && char.IsLowSurrogate(text[i + 1]))
            {
                builder?.Append(c).Append(text[i + 1]);
                i++;
                continue;
            }
            if (char.IsSurrogate(c))
            {
                builder ??= new StringBuilder(text, 0, i, text.Length);
                builder.Append('?');
                continue;
            }
            builder?.Append(c);
        }
        return builder?.ToString() ?? text;
    }

    /// <summary>
    /// MySQL varchar（按字符计）的写入结果：不超过 width 个字符时原样；超出部分只有空白时留前 width 个；超出部分有其它字符时
    /// 留前 width 个加第一个非空白字符（仍然超宽被拒）。
    /// </summary>
    public static string BoundChars(string text, int width)
    {
        var count = 0;
        for (var i = 0; i < text.Length; i += char.IsSurrogatePair(text, i) ? 2 : 1)
        {
            if (count == width)
            {
                return KeepOverflow(text[..i], text[i..]);
            }
            count++;
        }
        return text;
    }

    /// <summary>截到 MySQL varchar 的 width 个字符（代理对算一个字符、不拆开），落单的代理项换成 <c>?</c>。</summary>
    public static string TruncateChars(string text, int width)
    {
        var count = 0;
        for (var i = 0; i < text.Length; i += char.IsSurrogatePair(text, i) ? 2 : 1)
        {
            if (count == width)
            {
                return JavaUtf16(text[..i]);
            }
            count++;
        }
        return text;
    }

    /// <summary>MySQL text（按 UTF-8 字节计）的写入结果，规则同 <see cref="BoundChars"/>：前缀取不超过 limit 字节的完整字符。</summary>
    public static string BoundBytes(string text, int limit)
    {
        if (Encoding.UTF8.GetByteCount(text) <= limit)
        {
            return text;
        }
        var bytes = 0;
        for (var i = 0; i < text.Length;)
        {
            var size = char.IsSurrogatePair(text, i) ? 2 : 1;
            var charBytes = Encoding.UTF8.GetByteCount(text.AsSpan(i, size));
            if (bytes + charBytes > limit)
            {
                return KeepOverflow(text[..i], text[i..]);
            }
            bytes += charBytes;
            i += size;
        }
        return text;
    }

    private static string KeepOverflow(string prefix, string rest)
    {
        for (var i = 0; i < rest.Length; i++)
        {
            if (!IsMySqlSpace(rest[i]))
            {
                var size = char.IsSurrogatePair(rest, i) ? 2 : 1;
                return string.Concat(prefix.AsSpan(), rest.AsSpan(i, size));
            }
        }
        return prefix;
    }

    /// <summary>MySQL strict 模式下超宽部分可以截掉（只告警）的字符：空格与 \t\n\v\f\r（Go 在 MySQL 8.4.13 上核对过）。</summary>
    private static bool IsMySqlSpace(char c) => c == ' ' || (c >= '\t' && c <= '\r');
}
