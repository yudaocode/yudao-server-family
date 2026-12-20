using SqlSugar;

namespace Yudao.Framework.Db;

/// <summary>
/// 对应 Java BaseDO：审计字段由应用写入，逻辑删除列为 MySQL <c>bit(1)</c>。
/// </summary>
public abstract class BaseDO
{
    public DateTime CreateTime { get; set; }

    public DateTime UpdateTime { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Creator { get; set; }

    [SugarColumn(IsNullable = true)]
    public string? Updater { get; set; }

    public bool Deleted { get; set; }
}

/// <summary>
/// 对应 Java TenantBaseDO：带 tenant_id 列的表。
/// </summary>
public abstract class TenantBaseDO : BaseDO
{
    public long TenantId { get; set; }
}
