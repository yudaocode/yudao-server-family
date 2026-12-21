namespace Yudao.Framework.Excel;

/// <summary>
/// 导出单元格的种类。带字典的字段导出为标签文本。
/// </summary>
public enum ExcelCellKind
{
    /// <summary>Java 字段为 null：不写单元格。</summary>
    Empty = 0,

    /// <summary>文本：String、Long（LongStringConverter）、字典标签、JSON 文本。</summary>
    Text,

    /// <summary>数值：Integer。</summary>
    Number,

    /// <summary>日期：LocalDateTime，数值（序列值）加日期样式。</summary>
    DateTime,

    /// <summary>数值：BigDecimal、Double、Float。</summary>
    DecimalNumber,

    /// <summary>未指定字典的 Boolean。</summary>
    Boolean,
}
