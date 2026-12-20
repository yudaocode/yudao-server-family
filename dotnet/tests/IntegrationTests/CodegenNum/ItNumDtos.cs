using System.Text.Json.Serialization;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Validation;

namespace Yudao.Module.Infra.Itnum;

public sealed class ItNumSaveReqVO
{
    /// <summary>编号</summary>
    [JsonPropertyName("id")]
    public long? Id { get; set; }

    /// <summary>名字</summary>
    [JsonPropertyName("name")]
    [NotEmpty("名字不能为空")]
    public string? Name { get; set; }

    /// <summary>数量</summary>
    [JsonPropertyName("qty")]
    public int? Qty { get; set; }

    /// <summary>库存</summary>
    [JsonPropertyName("stock")]
    public int? Stock { get; set; }

    /// <summary>序号</summary>
    [JsonPropertyName("serial")]
    public long? Serial { get; set; }

    /// <summary>级别</summary>
    [JsonPropertyName("level")]
    public int? Level { get; set; }

    /// <summary>金额</summary>
    [JsonPropertyName("amount")]
    public string? Amount { get; set; }

    /// <summary>价格</summary>
    [JsonPropertyName("price")]
    public string? Price { get; set; }

    /// <summary>成本</summary>
    [JsonPropertyName("cost")]
    public string? Cost { get; set; }

    /// <summary>折扣</summary>
    [JsonPropertyName("discount")]
    public string? Discount { get; set; }

    /// <summary>费用</summary>
    [JsonPropertyName("fee")]
    public string? Fee { get; set; }

    /// <summary>得分</summary>
    [JsonPropertyName("score")]
    public string? Score { get; set; }

    /// <summary>重量</summary>
    [JsonPropertyName("weight")]
    public string? Weight { get; set; }

    /// <summary>比例</summary>
    [JsonPropertyName("ratio")]
    public string? Ratio { get; set; }

    /// <summary>费率</summary>
    [JsonPropertyName("rate")]
    public string? Rate { get; set; }

    /// <summary>出生日期</summary>
    [JsonPropertyName("birthday")]
    public DateOnly? Birthday { get; set; }

    /// <summary>到访时间</summary>
    [JsonPropertyName("visitTime")]
    public DateTime? VisitTime { get; set; }

    /// <summary>得分范围</summary>
    [JsonPropertyName("scoreRange")]
    public string? ScoreRange { get; set; }

    /// <summary>费率范围</summary>
    [JsonPropertyName("rateRange")]
    public string? RateRange { get; set; }

    /// <summary>别名一</summary>
    [JsonPropertyName("_1")]
    public int? X1 { get; set; }

    /// <summary>别名价格</summary>
    [JsonPropertyName("$price")]
    public string? Price2 { get; set; }

    /// <summary>别名X1</summary>
    [JsonPropertyName("x_1")]
    public int? X12 { get; set; }
}

public sealed class ItNumPageReqVO : PageParam
{
    /// <summary>名字</summary>
    [JsonPropertyName("name")]
    public string? Name { get; set; }

    /// <summary>数量</summary>
    [JsonPropertyName("qty")]
    public int? Qty { get; set; }

    /// <summary>库存</summary>
    [JsonPropertyName("stock")]
    public string? Stock { get; set; }

    /// <summary>序号</summary>
    [JsonPropertyName("serial")]
    public long?[]? Serial { get; set; }

    /// <summary>级别</summary>
    [JsonPropertyName("level")]
    public int?[]? Level { get; set; }

    /// <summary>金额</summary>
    [JsonPropertyName("amount")]
    public BigDecimal? Amount { get; set; }

    /// <summary>价格</summary>
    [JsonPropertyName("price")]
    public BigDecimal? Price { get; set; }

    /// <summary>成本</summary>
    [JsonPropertyName("cost")]
    public BigDecimal? Cost { get; set; }

    /// <summary>折扣</summary>
    [JsonPropertyName("discount")]
    public BigDecimal?[]? Discount { get; set; }

    /// <summary>费用</summary>
    [JsonPropertyName("fee")]
    public string? Fee { get; set; }

    /// <summary>得分</summary>
    [JsonPropertyName("score")]
    public double? Score { get; set; }

    /// <summary>重量</summary>
    [JsonPropertyName("weight")]
    public double? Weight { get; set; }

    /// <summary>比例</summary>
    [JsonPropertyName("ratio")]
    public double? Ratio { get; set; }

    /// <summary>费率</summary>
    [JsonPropertyName("rate")]
    public double? Rate { get; set; }

    /// <summary>出生日期</summary>
    [JsonPropertyName("birthday")]
    public string? Birthday { get; set; }

    /// <summary>到访时间</summary>
    [JsonPropertyName("visitTime")]
    public string? VisitTime { get; set; }

    /// <summary>得分范围</summary>
    [JsonPropertyName("scoreRange")]
    public double?[]? ScoreRange { get; set; }

    /// <summary>费率范围</summary>
    [JsonPropertyName("rateRange")]
    public float?[]? RateRange { get; set; }

    /// <summary>别名一</summary>
    [JsonPropertyName("_1")]
    public int? X1 { get; set; }

    /// <summary>别名价格</summary>
    [JsonPropertyName("$price")]
    public BigDecimal? Price2 { get; set; }

    /// <summary>别名X1</summary>
    [JsonPropertyName("x_1")]
    public int? X12 { get; set; }
}

public sealed class ItNumRespVO
{
    /// <summary>编号</summary>
    [JsonPropertyName("id")]
    public long Id { get; init; }

    /// <summary>名字</summary>
    [JsonPropertyName("name")]
    public string? Name { get; init; }

    /// <summary>数量</summary>
    [JsonPropertyName("qty")]
    public int? Qty { get; init; }

    /// <summary>库存</summary>
    [JsonPropertyName("stock")]
    public int? Stock { get; init; }

    /// <summary>序号</summary>
    [JsonPropertyName("serial")]
    public long? Serial { get; init; }

    /// <summary>级别</summary>
    [JsonPropertyName("level")]
    public int? Level { get; init; }

    /// <summary>金额</summary>
    [JsonPropertyName("amount")]
    public decimal? Amount { get; init; }

    /// <summary>价格</summary>
    [JsonPropertyName("price")]
    public decimal? Price { get; init; }

    /// <summary>成本</summary>
    [JsonPropertyName("cost")]
    public decimal? Cost { get; init; }

    /// <summary>折扣</summary>
    [JsonPropertyName("discount")]
    public decimal? Discount { get; init; }

    /// <summary>费用</summary>
    [JsonPropertyName("fee")]
    public decimal? Fee { get; init; }

    /// <summary>得分</summary>
    [JsonPropertyName("score")]
    public decimal? Score { get; init; }

    /// <summary>重量</summary>
    [JsonPropertyName("weight")]
    public decimal? Weight { get; init; }

    /// <summary>比例</summary>
    [JsonPropertyName("ratio")]
    public decimal? Ratio { get; init; }

    /// <summary>费率</summary>
    [JsonPropertyName("rate")]
    public decimal? Rate { get; init; }

    /// <summary>出生日期</summary>
    [JsonPropertyName("birthday")]
    public DateOnly? Birthday { get; init; }

    /// <summary>到访时间</summary>
    [JsonPropertyName("visitTime")]
    public DateTime? VisitTime { get; init; }

    /// <summary>得分范围</summary>
    [JsonPropertyName("scoreRange")]
    public decimal? ScoreRange { get; init; }

    /// <summary>费率范围</summary>
    [JsonPropertyName("rateRange")]
    public decimal? RateRange { get; init; }

    /// <summary>别名一</summary>
    [JsonPropertyName("_1")]
    public int? X1 { get; init; }

    /// <summary>别名价格</summary>
    [JsonPropertyName("$price")]
    public decimal? Price2 { get; init; }

    /// <summary>别名X1</summary>
    [JsonPropertyName("x_1")]
    public int? X12 { get; init; }

    /// <summary>创建时间</summary>
    [JsonPropertyName("createTime")]
    public DateTime CreateTime { get; init; }

    internal static ItNumRespVO Of(ItNumDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Qty = row.Qty,
        Stock = row.Stock,
        Serial = row.Serial,
        Level = row.Level,
        Amount = row.Amount,
        Price = row.Price,
        Cost = row.Cost,
        Discount = row.Discount,
        Fee = row.Fee,
        Score = row.Score,
        Weight = row.Weight,
        Ratio = row.Ratio,
        Rate = row.Rate,
        Birthday = row.Birthday.HasValue ? DateOnly.FromDateTime(row.Birthday.Value) : null,
        VisitTime = row.VisitTime,
        ScoreRange = row.ScoreRange,
        RateRange = row.RateRange,
        X1 = row.X1,
        Price2 = row.Price2,
        X12 = row.X12,
        CreateTime = row.CreateTime,
    };
}
