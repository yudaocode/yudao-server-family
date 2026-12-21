using Microsoft.AspNetCore.Mvc.Filters;
using Microsoft.Extensions.DependencyInjection;
using Yudao.Framework.Common.Exceptions;

namespace Yudao.Framework.Protection.Idempotent;

/// <summary>
/// 幂等特性，对应 Java <c>@Idempotent</c> + IdempotentAspect。本身就是 Action 过滤器，不用在 MVC 里额外登记：
/// 排在权限过滤器之后（Order 0），包住 Action；Key 已存在抛 900，Action 抛异常（含被异常过滤器处理的）时按
/// <see cref="DeleteKeyWhenException"/> 删除 Key。默认 1 秒、全局级别（<see cref="DefaultKeyResolver"/>）。服务由 <c>AddYudaoProtection</c> 注册。
/// </summary>
[AttributeUsage(AttributeTargets.Method, AllowMultiple = false, Inherited = true)]
public sealed class IdempotentAttribute : Attribute, IAsyncActionFilter, IOrderedFilter
{
    /// <summary>幂等的超时时间，默认 1；注意，如果执行时间超过它，请求还是会进来。</summary>
    public int Timeout { get; set; } = 1;

    /// <summary>时间单位，默认秒。</summary>
    public TimeUnit TimeUnit { get; set; } = TimeUnit.Seconds;

    /// <summary>提示信息，正在执行中的提示。</summary>
    public string Message { get; set; } = GlobalErrorCodes.RepeatedRequests.Msg;

    /// <summary>
    /// 使用的 Key 解析器类型：<see cref="DefaultKeyResolver"/>（全局级别）、<see cref="UserKeyResolver"/>（用户级别）、
    /// <see cref="ExpressionKeyResolver"/>（自定义表达式，由 <see cref="KeyArg"/> 计算）。
    /// </summary>
    public Type KeyResolver { get; set; } = typeof(DefaultKeyResolver);

    /// <summary>使用的 Key 参数。</summary>
    public string KeyArg { get; set; } = "";

    /// <summary>发生异常时删除 Key（Java <c>deleteKeyWhenException</c>）：业务出错后避免下次请求无法正常执行；默认 true。</summary>
    public bool DeleteKeyWhenException { get; set; } = true;

    public int Order { get; set; }

    public async Task OnActionExecutionAsync(ActionExecutingContext context, ActionExecutionDelegate next)
    {
        var services = context.HttpContext.RequestServices;
        var options = new IdempotentOptions
        {
            TimeoutMillis = TimeUnits.ToMillis(TimeUnit, Timeout),
            Message = Message,
            KeyResolver = ProtectionFilterSupport.ResolveKeyResolver(services, KeyResolver),
            KeyArg = KeyArg,
            DeleteKeyWhenException = DeleteKeyWhenException,
        };
        var idempotentLock = await services.GetRequiredService<IdempotentGuard>()
            .AcquireAsync(options, ProtectionFilterSupport.CreateKeyContext(context), context.HttpContext.RequestAborted)
            .ConfigureAwait(false);
        ActionExecutedContext executed;
        try
        {
            executed = await next().ConfigureAwait(false);
        }
        catch
        {
            await idempotentLock.FailAsync().ConfigureAwait(false);
            throw;
        }
        if (executed.Exception is not null)
        {
            await idempotentLock.FailAsync().ConfigureAwait(false);
        }
    }
}
