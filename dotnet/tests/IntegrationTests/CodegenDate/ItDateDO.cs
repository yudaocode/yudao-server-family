using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.Infra.Itdate;

/// <summary>
/// 日期查询演示（it_codegen_date），由代码生成器生成：继承 BaseDO 并按租户隔离。
/// </summary>
[SugarTable("it_codegen_date")]
internal sealed class ItDateDO : TenantBaseDO
{
    /// <summary>编号</summary>
    [SugarColumn(ColumnName = "id", IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    /// <summary>名字</summary>
    [SugarColumn(ColumnName = "name", IsNullable = true)]
    public string? Name { get; set; }

    /// <summary>出生日期</summary>
    [SugarColumn(ColumnName = "birthday", IsNullable = true)]
    public DateTime? Birthday { get; set; }

    /// <summary>到访日期</summary>
    [SugarColumn(ColumnName = "visit_date", IsNullable = true)]
    public DateTime? VisitDate { get; set; }

    /// <summary>到访时间</summary>
    [SugarColumn(ColumnName = "visit_time", IsNullable = true)]
    public DateTime? VisitTime { get; set; }
}
