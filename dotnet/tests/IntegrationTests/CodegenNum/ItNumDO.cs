using SqlSugar;
using Yudao.Framework.Db;

namespace Yudao.Module.Infra.Itnum;

/// <summary>
/// 数值查询演示（it_codegen_num），由代码生成器生成：继承 BaseDO 并按租户隔离。
/// </summary>
[SugarTable("it_codegen_num")]
internal sealed class ItNumDO : TenantBaseDO
{
    /// <summary>编号</summary>
    [SugarColumn(ColumnName = "id", IsPrimaryKey = true, IsIdentity = true)]
    public long Id { get; set; }

    /// <summary>名字</summary>
    [SugarColumn(ColumnName = "name", IsNullable = true)]
    public string? Name { get; set; }

    /// <summary>数量</summary>
    [SugarColumn(ColumnName = "qty", IsNullable = true)]
    public int? Qty { get; set; }

    /// <summary>库存</summary>
    [SugarColumn(ColumnName = "stock", IsNullable = true)]
    public int? Stock { get; set; }

    /// <summary>序号</summary>
    [SugarColumn(ColumnName = "serial", IsNullable = true)]
    public long? Serial { get; set; }

    /// <summary>级别</summary>
    [SugarColumn(ColumnName = "level", IsNullable = true)]
    public int? Level { get; set; }

    /// <summary>金额</summary>
    [SugarColumn(ColumnName = "amount", IsNullable = true)]
    public decimal? Amount { get; set; }

    /// <summary>价格</summary>
    [SugarColumn(ColumnName = "price", IsNullable = true)]
    public decimal? Price { get; set; }

    /// <summary>成本</summary>
    [SugarColumn(ColumnName = "cost", IsNullable = true)]
    public decimal? Cost { get; set; }

    /// <summary>折扣</summary>
    [SugarColumn(ColumnName = "discount", IsNullable = true)]
    public decimal? Discount { get; set; }

    /// <summary>费用</summary>
    [SugarColumn(ColumnName = "fee", IsNullable = true)]
    public decimal? Fee { get; set; }

    /// <summary>得分</summary>
    [SugarColumn(ColumnName = "score", IsNullable = true)]
    public decimal? Score { get; set; }

    /// <summary>重量</summary>
    [SugarColumn(ColumnName = "weight", IsNullable = true)]
    public decimal? Weight { get; set; }

    /// <summary>比例</summary>
    [SugarColumn(ColumnName = "ratio", IsNullable = true)]
    public decimal? Ratio { get; set; }

    /// <summary>费率</summary>
    [SugarColumn(ColumnName = "rate", IsNullable = true)]
    public decimal? Rate { get; set; }

    /// <summary>出生日期</summary>
    [SugarColumn(ColumnName = "birthday", IsNullable = true)]
    public DateTime? Birthday { get; set; }

    /// <summary>到访时间</summary>
    [SugarColumn(ColumnName = "visit_time", IsNullable = true)]
    public DateTime? VisitTime { get; set; }

    /// <summary>得分范围</summary>
    [SugarColumn(ColumnName = "score_range", IsNullable = true)]
    public decimal? ScoreRange { get; set; }

    /// <summary>费率范围</summary>
    [SugarColumn(ColumnName = "rate_range", IsNullable = true)]
    public decimal? RateRange { get; set; }

    /// <summary>别名一</summary>
    [SugarColumn(ColumnName = "c_1", IsNullable = true)]
    public int? X1 { get; set; }

    /// <summary>别名价格</summary>
    [SugarColumn(ColumnName = "c_price", IsNullable = true)]
    public decimal? Price2 { get; set; }

    /// <summary>别名X1</summary>
    [SugarColumn(ColumnName = "x_1", IsNullable = true)]
    public int? X12 { get; set; }
}
