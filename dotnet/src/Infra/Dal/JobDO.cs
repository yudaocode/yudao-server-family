using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.Infra.Dal;

/// <summary>
/// 定时任务 infra_job（Java @TenantIgnore 的 JobDO：表没有 tenant_id 列，所有租户共用）。执行日志见 <see cref="JobLogDO"/>。
/// </summary>
[SugarTable("infra_job")]
internal sealed class JobDO : BaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Name { get; set; } = "";

    public int Status { get; set; }

    public string HandlerName { get; set; } = "";

    [SugarColumn(IsNullable = true)]
    public string? HandlerParam { get; set; }

    public string CronExpression { get; set; } = "";

    public int RetryCount { get; set; }

    public int RetryInterval { get; set; }

    public int MonitorTimeout { get; set; }
}
