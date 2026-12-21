namespace Yudao.Framework.Excel;

/// <summary>
/// 导出单元格的种类。不需要 Boolean 与 Double 单元格（没有 VO 用到，Boolean 字段都经字典转成文本），也没有 LocalDate。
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
}
