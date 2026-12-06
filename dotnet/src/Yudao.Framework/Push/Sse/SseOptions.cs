using System.Globalization;
using System.Text.RegularExpressions;

namespace Yudao.Framework.Push.Sse;

/// <summary>
/// yudao.sse.*（SseProperties）。路径固定为默认值 <c>/infra/sse</c>，发送者只有 local。
/// </summary>
public sealed partial record SseOptions
{
    /// <summary>连接地址前缀（yudao.sse.path 的默认值），不在 /admin-api 下。</summary>
    public const string Path = "/infra/sse";

    /// <summary>yudao.sse.enable，默认 false：关闭时没有 /infra/sse 的连接路由，发送入口什么也不做。</summary>
    public bool Enable { get; init; }

    public TimeSpan HeartbeatInterval { get; init; } = TimeSpan.FromSeconds(25);

    public TimeSpan EmitterTimeout { get; init; } = TimeSpan.FromMinutes(30);

    public TimeSpan RetryInterval { get; init; } = TimeSpan.FromSeconds(5);

    public TimeSpan SendTimeout { get; init; } = TimeSpan.FromSeconds(3);

    public int MaxSendFailures { get; init; } = 3;

    /// <summary>时长至少 1 毫秒（@DurationMin(millis = 1)），连续失败次数至少 1；不合法时抛出，服务不启动。</summary>
    public void Validate()
    {
        foreach (var (name, value) in new[]
                 {
                     ("心跳间隔", HeartbeatInterval), ("连接超时时间", EmitterTimeout), ("重连间隔", RetryInterval), ("发送超时时间", SendTimeout),
                 })
        {
            if (value < TimeSpan.FromMilliseconds(1))
            {
                throw new InvalidOperationException($"SSE 的{name}必须大于 0（至少 1ms）");
            }
        }
        if (MaxSendFailures < 1)
        {
            throw new InvalidOperationException("SSE 的最大连续失败次数不能小于 1");
        }
    }

    /// <summary>
    /// 环境变量里的时长：毫秒整数，或 Go 的写法（<c>25s</c>、<c>500ms</c>、<c>1m30s</c>，单位 ms、s、m、h，数值可带小数），与 Go 版一致；
    /// 不接受 Spring 的 <c>PT25S</c>、<c>1d</c>。
    /// </summary>
    public static TimeSpan ParseDuration(string name, string value)
    {
        var text = value.Trim();
        if (long.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var millis))
        {
            return TimeSpan.FromMilliseconds(millis);
        }
        if (!DurationPattern().IsMatch(text))
        {
            throw new InvalidOperationException($"{name} 不是合法的时长：{value}（写成毫秒整数或 25s、500ms 这样的时长）");
        }
        var total = 0d;
        foreach (Match part in DurationPart().Matches(text))
        {
            var number = double.Parse(part.Groups[1].Value, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture);
            total += part.Groups[2].Value switch
            {
                "ms" => number,
                "s" => number * 1000,
                "m" => number * 60_000,
                _ => number * 3_600_000,
            };
        }
        return TimeSpan.FromMilliseconds(Math.Floor(total));
    }

    [GeneratedRegex(@"^(?:\d+(?:\.\d+)?(?:ms|s|m|h))+$")]
    private static partial Regex DurationPattern();

    [GeneratedRegex(@"(\d+(?:\.\d+)?)(ms|s|m|h)")]
    private static partial Regex DurationPart();
}
