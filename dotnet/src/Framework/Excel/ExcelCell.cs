using System.Globalization;
using System.Text;

namespace Yudao.Framework.Excel;

/// <summary>
/// 导出的一个单元格，按 Java 字段类型取值：Long 写文本（避免 Excel 按双精度丢失精度，LongStringConverter）、Integer 写数值、
/// LocalDateTime 写日期、String 写文本、null 不写。<c>default</c> 就是空单元格。
/// 注意 .NET DTO 的 C# 类型不能推断单元格类型（例如 <c>long?</c> 在 Java 里可能是 Integer），所以由列定义显式选择。
/// </summary>
public readonly record struct ExcelCell
{
    private ExcelCell(ExcelCellKind kind, string? textValue, long integerValue, DateTime dateTimeValue)
    {
        Kind = kind;
        TextValue = textValue;
        IntegerValue = integerValue;
        DateTimeValue = dateTimeValue;
    }

    public ExcelCellKind Kind { get; }

    /// <summary>文本单元格的内容，其它种类为 null。</summary>
    public string? TextValue { get; }

    /// <summary>数值单元格的内容，其它种类为 0。</summary>
    public long IntegerValue { get; }

    /// <summary>日期单元格的墙上时间，其它种类为默认值。</summary>
    public DateTime DateTimeValue { get; }

    /// <summary>空单元格（Java 字段为 null）。</summary>
    public static ExcelCell Empty => default;

    /// <summary>Java String：文本单元格；null 为空单元格，空串是内容为空串的文本单元格。</summary>
    public static ExcelCell OfText(string? value) =>
        value is null ? default : new ExcelCell(ExcelCellKind.Text, value, 0, default);

    /// <summary>Java Long：十进制文本。</summary>
    public static ExcelCell OfLong(long? value) =>
        value is null ? default : OfText(value.Value.ToString(CultureInfo.InvariantCulture));

    /// <summary>Java Integer：数值单元格。</summary>
    public static ExcelCell OfInteger(long? value) =>
        value is null ? default : new ExcelCell(ExcelCellKind.Number, null, value.Value, default);

    public static ExcelCell OfDecimal(decimal? value) =>
        value is null ? default : new ExcelCell(ExcelCellKind.DecimalNumber, value.Value.ToString(CultureInfo.InvariantCulture), 0, default);

    public static ExcelCell OfBoolean(bool? value) =>
        value is null ? default : new ExcelCell(ExcelCellKind.Boolean, null, value.Value ? 1 : 0, default);

    /// <summary>Java LocalDateTime：日期单元格，按墙上时间写入。</summary>
    public static ExcelCell OfDateTime(DateTime? value) =>
        value is null ? default : new ExcelCell(ExcelCellKind.DateTime, null, 0, value.Value);

    /// <summary>
    /// 参与列宽计算的「宽度文字」的 UTF-8 字节数：文本为原文，数值为十进制整数（BigDecimal#toString），日期为 LocalDateTime#toString；
    /// 空单元格不参与。
    /// </summary>
    internal bool TryGetWidth(out int width)
    {
        switch (Kind)
        {
            case ExcelCellKind.Text:
                width = Encoding.UTF8.GetByteCount(TextValue!);
                return true;
            case ExcelCellKind.Number:
                width = IntegerValue.ToString(CultureInfo.InvariantCulture).Length;
                return true;
            case ExcelCellKind.DecimalNumber:
                width = TextValue!.Length;
                return true;
            case ExcelCellKind.DateTime:
                width = JavaDateTimeText.ToLocalDateTimeString(DateTimeValue).Length;
                return true;
            default:
                width = 0;
                return false;
        }
    }
}
