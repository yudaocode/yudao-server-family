using Microsoft.Extensions.Logging;
using Yudao.Framework.Common.Exceptions;

namespace Yudao.Framework.Protection.Ratelimiter;

/// <summary>
/// 限流的参数，对应 Java <c>@RateLimiter</c> 的各属性；窗口按整秒计（Java <c>timeUnit.toSeconds(time)</c>，舍去不足 1 秒的部分）。
/// </summary>
public sealed record RateLimiterOptions
{
    /// <summary>限流窗口的秒数，默认 1 秒。</summary>
    public long IntervalSeconds { get; init; } = 1;

    /// <summary>窗口内允许的次数，默认 100。</summary>
    public int Count { get; init; } = 100;

    /// <summary>请求过快的提示，为空白时用 TOO_MANY_REQUESTS 的文案（Hutool <c>StrUtil.blankToDefault</c>）。</summary>
    public string Message { get; init; } = "";

    /// <summary>Key 解析器，默认全局级别。</summary>
    public IKeyResolver KeyResolver { get; init; } = new DefaultKeyResolver();

    /// <summary>传给表达式解析器的参数。</summary>
    public string KeyArg { get; init; } = "";

    /// <summary>选项不合法时按系统异常处理（Redisson 的限流器同样要求窗口与次数为正）。</summary>
    internal void Validate()
    {
        if (IntervalSeconds < 1)
        {
            throw new InvalidOperationException("限流窗口必须至少 1 秒");
        }
        if (IntervalSeconds > long.MaxValue / 1000)
        {
            throw new InvalidOperationException("限流窗口过大");
        }
        if (Count < 1)
        {
            throw new InvalidOperationException("限流次数必须至少 1");
        }
    }
}

/// <summary>
/// 限流的存储，对应 Java RateLimiterRedisDAO#tryAcquire。
/// </summary>
public interface IRateLimiterStore
{
    /// <summary>在 <paramref name="intervalSeconds"/> 秒的窗口内最多放行 <paramref name="count"/> 次，取 1 个许可；拿到为 true，被限流为 false。</summary>
    Task<bool> TryAcquireAsync(string key, int count, long intervalSeconds, CancellationToken cancellationToken);
}

/// <summary>
/// 限流检查，对应 Java RateLimiterAspect：解析 Key 后取 1 个许可，拿不到抛 <see cref="ServiceException"/>（429，特性文案；空白时用默认文案）。
/// </summary>
public sealed partial class RateLimiterService(IRateLimiterStore store, ILogger<RateLimiterService> logger)
{
    public async Task CheckAsync(RateLimiterOptions options, KeyContext key, CancellationToken cancellationToken)
    {
        options.Validate();
        var resolved = options.KeyResolver.Resolve(key, options.KeyArg);
        var acquired = await store.TryAcquireAsync(resolved, options.Count, options.IntervalSeconds, cancellationToken).ConfigureAwait(false);
        if (acquired)
        {
            return;
        }
        LogLimited(logger, key.Method);
        var message = string.IsNullOrWhiteSpace(options.Message) ? GlobalErrorCodes.TooManyRequests.Msg : options.Message;
        throw new ServiceException(GlobalErrorCodes.TooManyRequests.Code, message);
    }

    // 只记方法，不记参数：参数可能很长或含敏感输入
    [LoggerMessage(Level = LogLevel.Information, Message = "[beforePointCut] 请求过于频繁 method={Method}")]
    private static partial void LogLimited(ILogger logger, string method);
}
