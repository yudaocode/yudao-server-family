using System.Globalization;
using System.Text;
using Microsoft.Extensions.Logging;
using Yudao.Framework.Db;
using Yudao.Framework.Job;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Job;

/// <summary>
/// Java <c>DemoJob</c>（<c>@TenantJob</c>）：逐个租户统计用户数量，结果是「租户编号 → 用户数量：N」的 JSON 对象。
/// 租户取全部未删除的（TenantServiceImpl#getTenantIdList，含停用与过期的），用户按租户、不套数据权限（调度线程没有登录用户）。
/// 某个租户出错时该租户的值是错误文案；没有租户时返回 null（日志的结果不写）。
/// 与 Java 的差异：各租户按编号升序依次执行（Java parallelStream 并行）；键的顺序按 ConcurrentHashMap 依次放入后的遍历顺序
/// （<see cref="ConcurrentHashMapOrder"/> 模拟；Java 的桶内顺序取决于并行写入的先后，只有放入顺序相同时才一致）。
/// </summary>
internal sealed partial class DemoJob(DemoJobRepository repository, ILogger<DemoJob> logger) : IJobHandler
{
    public string Name => "demoJob";

    public async Task<string?> ExecuteAsync(string? param, CancellationToken cancellationToken)
    {
        var tenantIds = await repository.ListTenantIdsAsync().ConfigureAwait(false);
        if (tenantIds.Count == 0)
        {
            return null;
        }
        var results = new Dictionary<long, string>(tenantIds.Count);
        foreach (var tenantId in tenantIds)
        {
            cancellationToken.ThrowIfCancellationRequested();
            try
            {
                results[tenantId] = "用户数量：" + (await repository.CountUsersAsync(tenantId).ConfigureAwait(false)).ToString(CultureInfo.InvariantCulture);
            }
#pragma warning disable CA1031 // TenantUtils#executeIgnore 之外的租户出错：该租户的值记错误文案，其它租户照常
            catch (Exception exception)
#pragma warning restore CA1031
            {
                LogTenantFailed(logger, tenantId, exception.GetType().Name);
                results[tenantId] = RootCauseMessage(exception);
            }
        }
        var output = new StringBuilder("{");
        var first = true;
        foreach (var tenantId in ConcurrentHashMapOrder.KeyOrder(tenantIds))
        {
            if (!first)
            {
                output.Append(',');
            }
            first = false;
            AppendJsonString(output, tenantId.ToString(CultureInfo.InvariantCulture));
            output.Append(':');
            AppendJsonString(output, results[tenantId]);
        }
        return output.Append('}').ToString();
    }

    private static string RootCauseMessage(Exception exception)
    {
        while (exception.InnerException is { } inner)
        {
            exception = inner;
        }
        return exception.Message;
    }

    /// <summary>Jackson 写字符串：转义引号、反斜杠与控制字符（U+0000–U+001F），其余原样。</summary>
    internal static void AppendJsonString(StringBuilder output, string text)
    {
        output.Append('"');
        foreach (var c in text)
        {
            switch (c)
            {
                case '"':
                    output.Append("\\\"");
                    break;
                case '\\':
                    output.Append("\\\\");
                    break;
                case '\n':
                    output.Append("\\n");
                    break;
                case '\r':
                    output.Append("\\r");
                    break;
                case '\t':
                    output.Append("\\t");
                    break;
                case '\b':
                    output.Append("\\b");
                    break;
                case '\f':
                    output.Append("\\f");
                    break;
                case < ' ':
                    output.Append("\\u").Append(((int)c).ToString("X4", CultureInfo.InvariantCulture));
                    break;
                default:
                    output.Append(c);
                    break;
            }
        }
        output.Append('"');
    }

    [LoggerMessage(Level = LogLevel.Error, Message = "[execute][租户执行 Job 发生异常 tenantId={TenantId} type={Type}")]
    private static partial void LogTenantFailed(ILogger logger, long tenantId, string type);
}

/// <summary>DemoJob 的查询：全部未删除的租户编号与某个租户的未删除用户数。</summary>
internal sealed class DemoJobRepository(DbFactory dbFactory)
{
    public async Task<List<long>> ListTenantIdsAsync() =>
        [.. (await dbFactory.Create().QueryableNoTenant<TenantDO>().OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false)).Select(it => it.Id)];

    public async Task<int> CountUsersAsync(long tenantId) =>
        await dbFactory.Create().TenantQueryable<AdminUserDO>(TenantScope.Of(tenantId)).CountAsync().ConfigureAwait(false);
}
