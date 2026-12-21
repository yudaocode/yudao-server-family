using Microsoft.Extensions.Logging;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Job;

namespace Yudao.Module.System.Job;

/// <summary>
/// 物理删除过期 N 天的令牌（Java <c>TokenCleanJob</c>，<c>@TenantIgnore</c>）：先清理刷新令牌，再清理访问令牌，各按 expires_time 早于 14 天前、
/// 每批 100 行。令牌表的清理 SQL 在 <see cref="TokenCleanRepository"/>（不经 OAuth2TokenService）。
/// </summary>
internal sealed partial class TokenCleanJob(TokenCleanRepository tokens, ILogger<TokenCleanJob> logger) : IJobHandler
{
    /// <summary>清理过期（14）天的令牌。</summary>
    internal const int CleanRetainDay = 14;

    /// <summary>每次删除间隔的条数，如果值太高可能会造成数据库的压力过大。</summary>
    internal const int DeleteLimit = 100;

    public string Name => "tokenCleanJob";

    public async Task<string?> ExecuteAsync(string? param, CancellationToken cancellationToken)
    {
        var refreshCount = await tokens.CleanRefreshTokenAsync(CleanRetainDay, DeleteLimit, cancellationToken).ConfigureAwait(false);
        LogRefreshCleaned(logger, refreshCount);
        var accessCount = await tokens.CleanAccessTokenAsync(CleanRetainDay, DeleteLimit, cancellationToken).ConfigureAwait(false);
        LogAccessCleaned(logger, accessCount);
        return $"定时执行清理刷新令牌数量 {refreshCount} 个，访问令牌数量 {accessCount} 个";
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "[execute][定时执行清理刷新令牌数量 ({Count}) 个]")]
    private static partial void LogRefreshCleaned(ILogger logger, int count);

    [LoggerMessage(Level = LogLevel.Information, Message = "[execute][定时执行清理访问令牌数量 ({Count}) 个]")]
    private static partial void LogAccessCleaned(ILogger logger, int count);
}

/// <summary>
/// 令牌的物理清理（Java OAuth2TokenServiceImpl#cleanRefreshToken、cleanAccessToken）：删除 expires_time 早于「现在减 N 天」的行，
/// 忽略租户与逻辑删除标记。
/// </summary>
internal sealed class TokenCleanRepository(DbFactory dbFactory, AppClock clock)
{
    public Task<int> CleanRefreshTokenAsync(int exceedDay, int deleteLimit, CancellationToken cancellationToken) =>
        CleanAsync("system_oauth2_refresh_token", exceedDay, deleteLimit, cancellationToken);

    public Task<int> CleanAccessTokenAsync(int exceedDay, int deleteLimit, CancellationToken cancellationToken) =>
        CleanAsync("system_oauth2_access_token", exceedDay, deleteLimit, cancellationToken);

    /// <summary>截止值同 Java <c>LocalDateTime.now().minusDays(exceedDay)</c>：服务时区的墙上时间按日历减天数。</summary>
    private Task<int> CleanAsync(string table, int exceedDay, int deleteLimit, CancellationToken cancellationToken) =>
        CleanQueries.CleanBeforeAsync(dbFactory.Create(), table, "expires_time", clock.Now().AddDays(-exceedDay), deleteLimit, cancellationToken);
}
