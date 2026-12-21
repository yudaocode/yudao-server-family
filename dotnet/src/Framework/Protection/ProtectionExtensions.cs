using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using StackExchange.Redis;
using Yudao.Framework.Protection.Idempotent;
using Yudao.Framework.Protection.Ratelimiter;

namespace Yudao.Framework.Protection;

/// <summary>
/// protection（限流、幂等）的装配，对应 Java yudao-spring-boot-starter-protection 的 ratelimiter 与 idempotent 两部分。
/// 用法：在 Action 上写 <see cref="RateLimiterAttribute"/>、<see cref="IdempotentAttribute"/>，它们本身是 Action 过滤器，不需要 MVC 登记。
/// </summary>
public static class ProtectionExtensions
{
    /// <summary>
    /// 注册 Key 解析器、限流与幂等的服务，存储用 Redis（<see cref="RedisRateLimiterStore"/>、<see cref="RedisIdempotentStore"/>），
    /// 需要 DI 里已经有 <see cref="IConnectionMultiplexer"/>。<see cref="IKeyExpressionEvaluator"/> 由使用表达式级别时自行注册。
    /// 存储已经被注册（如测试替换）时保留已有的注册。
    /// </summary>
    public static IServiceCollection AddYudaoProtection(this IServiceCollection services)
    {
        services.TryAddSingleton<DefaultKeyResolver>();
        services.TryAddSingleton<UserKeyResolver>();
        services.TryAddSingleton<ClientIpKeyResolver>();
        services.TryAddSingleton<ServerNodeKeyResolver>();
        services.TryAddSingleton<ExpressionKeyResolver>();
        services.TryAddSingleton<IRateLimiterStore>(provider => new RedisRateLimiterStore(provider.GetRequiredService<IConnectionMultiplexer>()));
        services.TryAddSingleton<IIdempotentStore>(provider => new RedisIdempotentStore(provider.GetRequiredService<IConnectionMultiplexer>()));
        services.TryAddSingleton<RateLimiterService>();
        services.TryAddSingleton<IdempotentGuard>();
        return services;
    }

    /// <summary>同上，并把给定的 Redis 连接登记为 <see cref="IConnectionMultiplexer"/>（已登记则保留）。</summary>
    public static IServiceCollection AddYudaoProtection(this IServiceCollection services, IConnectionMultiplexer redis)
    {
        ArgumentNullException.ThrowIfNull(redis);
        services.TryAddSingleton(redis);
        return services.AddYudaoProtection();
    }
}
