using Microsoft.Extensions.Logging;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Job;

namespace Yudao.Module.Infra.Job;

/// <summary>
/// Infra 自带的三个清理任务（Java JobLogCleanJob、AccessLogCleanJob、ErrorLogCleanJob）：物理删除创建时间早于 14 天前的日志，每批 100 行，
/// 结果文案照 Java 的 <c>String.format</c>。处理器标注 <c>@TenantIgnore</c>，忽略租户。
/// </summary>
internal sealed partial class CleanJobHandler(string name, string label, string table, DbFactory dbFactory, AppClock clock,
    ILogger<CleanJobHandler> logger) : IJobHandler
{
    /// <summary>清理超过（14）天的日志。</summary>
    internal const int CleanRetainDay = 14;

    /// <summary>每次删除间隔的条数，如果值太高可能会造成数据库的压力过大。</summary>
    internal const int DeleteLimit = 100;

    public string Name => name;

    public async Task<string?> ExecuteAsync(string? param, CancellationToken cancellationToken)
    {
        // Java LocalDateTime.now().minusDays(14)：服务时区墙上时间按日历减天数，不再经过时区规则
        var before = clock.Now().AddDays(-CleanRetainDay);
        var count = await CleanQueries.CleanBeforeAsync(dbFactory.Create(), table, "create_time", before, DeleteLimit, cancellationToken)
            .ConfigureAwait(false);
        LogCleaned(logger, label, count);
        return $"定时执行清理{label}数量 {count} 个";
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "[execute][定时执行清理{Label}数量 ({Count}) 个]")]
    private static partial void LogCleaned(ILogger logger, string label, int count);
}
