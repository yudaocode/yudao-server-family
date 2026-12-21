using Microsoft.AspNetCore.Mvc.Filters;
using Microsoft.Extensions.DependencyInjection;

namespace Yudao.Framework.Protection.Ratelimiter;

/// <summary>
/// 限流特性，对应 Java <c>@RateLimiter</c> + RateLimiterAspect。本身就是 Action 过滤器，不用在 MVC 里额外登记：
/// 排在权限过滤器之后（Order 0）、Action 之前，每次请求按 Key 取 1 个许可，拿不到抛 429。
/// 默认每 1 秒 100 次、全局级别（<see cref="DefaultKeyResolver"/>）。服务由 <c>AddYudaoProtection</c> 注册。
/// </summary>
[AttributeUsage(AttributeTargets.Method, AllowMultiple = false, Inherited = true)]
public sealed class RateLimiterAttribute : Attribute, IAsyncActionFilter, IOrderedFilter
{
    /// <summary>限流时间，默认 1。</summary>
    public int Time { get; set; } = 1;

    /// <summary>时间单位，默认秒；按整秒计，不足 1 秒的部分舍去，换算后小于 1 秒按系统异常。</summary>
    public TimeUnit TimeUnit { get; set; } = TimeUnit.Seconds;

    /// <summary>限流次数，默认 100。</summary>
    public int Count { get; set; } = 100;

    /// <summary>提示信息，为空白时用 429 的默认文案。</summary>
    public string Message { get; set; } = "";

    /// <summary>
    /// 使用的 Key 解析器类型：<see cref="DefaultKeyResolver"/>（全局级别）、<see cref="UserKeyResolver"/>（用户级别）、
    /// <see cref="ClientIpKeyResolver"/>（IP 级别）、<see cref="ServerNodeKeyResolver"/>（节点级别）、
    /// <see cref="ExpressionKeyResolver"/>（自定义表达式，由 <see cref="KeyArg"/> 计算）。
    /// </summary>
    public Type KeyResolver { get; set; } = typeof(DefaultKeyResolver);

    /// <summary>使用的 Key 参数。</summary>
    public string KeyArg { get; set; } = "";

    public int Order { get; set; }

    public async Task OnActionExecutionAsync(ActionExecutingContext context, ActionExecutionDelegate next)
    {
        var services = context.HttpContext.RequestServices;
        var options = new RateLimiterOptions
        {
            IntervalSeconds = TimeUnits.ToSeconds(TimeUnit, Time),
            Count = Count,
            Message = Message,
            KeyResolver = ProtectionFilterSupport.ResolveKeyResolver(services, KeyResolver),
            KeyArg = KeyArg,
        };
        await services.GetRequiredService<RateLimiterService>()
            .CheckAsync(options, ProtectionFilterSupport.CreateKeyContext(context), context.HttpContext.RequestAborted)
            .ConfigureAwait(false);
        await next().ConfigureAwait(false);
    }
}
