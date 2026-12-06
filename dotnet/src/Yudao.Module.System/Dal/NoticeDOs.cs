using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.System.Dal;

/// <summary>
/// 通知公告 system_notice（Java NoticeDO 继承 BaseDO、没有 @TenantIgnore；表有 tenant_id 列，按租户隔离）。
/// content NOT NULL 没有默认值，status 默认 0：插入时 null 列不写，content 为 null 由数据库报错。
/// </summary>
[SugarTable("system_notice")]
internal sealed class NoticeDO : TenantBaseDO
{
    [SugarColumn(IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    public string Title { get; set; } = "";

    public int Type { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Content { get; set; }

    [SugarColumn(IsNullable = true)]
    public int? Status { get; set; }
}
