using System.Net;
using System.Reflection;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Abstractions;
using Microsoft.AspNetCore.Mvc.Controllers;
using Microsoft.AspNetCore.Mvc.Filters;
using Microsoft.AspNetCore.Mvc.ModelBinding;
using Microsoft.AspNetCore.Routing;
using Yudao.Framework.Protection.Idempotent;
using Yudao.Framework.Protection.Ratelimiter;
using Yudao.Framework.Security;
using Yudao.Framework.Web;

namespace Yudao.UnitTests.Protection;

/// <summary>手动推进的毫秒时钟，限流窗口与幂等超时按它计算。</summary>
internal sealed class FakeClock
{
    public long NowMillis { get; private set; } = 1_000_000;

    public void Advance(long millis) => NowMillis += millis;
}

/// <summary>
/// 限流存储的内存实现，窗口语义同 Redisson OVERALL：任意长度为窗口的区间内最多放行 count 次，许可在发放满一个窗口后归还。
/// 限流检查本身（Key 解析、选项校验、429 文案）用真实的 <see cref="RateLimiterService"/>。
/// </summary>
internal sealed class InMemoryRateLimiterStore(FakeClock clock) : IRateLimiterStore
{
    private readonly Lock _lock = new();
    private readonly Dictionary<string, List<long>> _grants = [];

    public List<(string Key, int Count, long IntervalSeconds)> Calls { get; } = [];

    public Exception? Error { get; set; }

    public Task<bool> TryAcquireAsync(string key, int count, long intervalSeconds, CancellationToken cancellationToken)
    {
        if (Error is { } error)
        {
            return Task.FromException<bool>(error);
        }
        lock (_lock)
        {
            Calls.Add((key, count, intervalSeconds));
            if (!_grants.TryGetValue(key, out var grants))
            {
                grants = [];
                _grants[key] = grants;
            }
            var threshold = clock.NowMillis - intervalSeconds * 1000;
            grants.RemoveAll(time => time <= threshold);
            if (grants.Count >= count)
            {
                return Task.FromResult(false);
            }
            grants.Add(clock.NowMillis);
            return Task.FromResult(true);
        }
    }
}

/// <summary>幂等存储的内存实现：SET NX 带过期，过期按 <see cref="FakeClock"/>。</summary>
internal sealed class InMemoryIdempotentStore(FakeClock clock) : IIdempotentStore
{
    private readonly Lock _lock = new();
    private readonly Dictionary<string, long> _expiry = [];

    public List<(string Key, long TimeoutMillis)> Sets { get; } = [];

    public List<string> Deleted { get; } = [];

    public Exception? DeleteError { get; set; }

    public bool Contains(string key)
    {
        lock (_lock)
        {
            return _expiry.TryGetValue(key, out var expiry) && expiry > clock.NowMillis;
        }
    }

    public Task<bool> SetIfAbsentAsync(string key, long timeoutMillis, CancellationToken cancellationToken)
    {
        lock (_lock)
        {
            Sets.Add((key, timeoutMillis));
            if (_expiry.TryGetValue(key, out var expiry) && expiry > clock.NowMillis)
            {
                return Task.FromResult(false);
            }
            _expiry[key] = clock.NowMillis + timeoutMillis;
            return Task.FromResult(true);
        }
    }

    public Task DeleteAsync(string key, CancellationToken cancellationToken)
    {
        if (cancellationToken.IsCancellationRequested)
        {
            return Task.FromCanceled(cancellationToken);
        }
        if (DeleteError is { } error)
        {
            return Task.FromException(error);
        }
        lock (_lock)
        {
            Deleted.Add(key);
            _expiry.Remove(key);
        }
        return Task.CompletedTask;
    }
}

/// <summary>被过滤器拦截的 Action 所在的控制器，只用来提供方法签名。</summary>
public sealed class SampleController
{
    public void Create(string name, int count, object? service)
    {
    }
}

/// <summary>构造 Action 执行上下文并驱动过滤器：登录用户、客户端 IP、Action 实参与 next 的行为都可配置。</summary>
internal sealed class FilterHarness
{
    /// <summary><c>SampleController.Create</c> 的方法签名，同 <c>ProtectionFilterSupport</c> 的拼法。</summary>
    public const string Signature =
        "Yudao.UnitTests.Protection.SampleController.Create(System.String, System.Int32, System.Object)";

    public FilterHarness(IServiceProvider services, long? userId = null, string? clientIp = null, string name = "x", int count = 5)
    {
        var http = new DefaultHttpContext { RequestServices = services };
        if (clientIp is not null)
        {
            http.Connection.RemoteIpAddress = IPAddress.Parse(clientIp);
        }
        if (userId is { } id)
        {
            RequestSecurityState.Of(http).User = new LoginUser { Id = id, UserType = 2, TenantId = 1, ExpiresTime = DateTime.UnixEpoch };
        }
        var method = typeof(SampleController).GetMethod(nameof(SampleController.Create))!;
        var descriptor = new ControllerActionDescriptor
        {
            ControllerTypeInfo = typeof(SampleController).GetTypeInfo(),
            MethodInfo = method,
            Parameters =
            [
                new ParameterDescriptor { Name = "name", ParameterType = typeof(string) },
                new ParameterDescriptor { Name = "count", ParameterType = typeof(int) },
                new ParameterDescriptor
                {
                    Name = "service",
                    ParameterType = typeof(object),
                    BindingInfo = new BindingInfo { BindingSource = BindingSource.Services },
                },
            ],
        };
        Context = new ActionExecutingContext(
            new ActionContext(http, new RouteData(), descriptor),
            new List<IFilterMetadata>(),
            new Dictionary<string, object?> { ["name"] = name, ["count"] = count, ["service"] = new object() },
            new SampleController());
    }

    public ActionExecutingContext Context { get; }

    /// <summary>next 被调用的次数。</summary>
    public int Invocations { get; private set; }

    /// <summary>next 直接抛出（Action 之外的异常传播路径）。</summary>
    public Exception? Throw { get; set; }

    /// <summary>next 正常返回，但 <see cref="ActionExecutedContext.Exception"/> 为它（Action 抛出的异常）。</summary>
    public Exception? ActionFailure { get; set; }

    public ActionExecutionDelegate Next => () =>
    {
        Invocations++;
        if (Throw is not null)
        {
            throw Throw;
        }
        return Task.FromResult(new ActionExecutedContext(Context, Context.Filters, Context.Controller) { Exception = ActionFailure });
    };
}
