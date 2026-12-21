namespace Yudao.Framework.Excel;

/// <summary>
/// 写出器的字节风格（设计文档 D1）。目前只有方案 A：与 Go、Rust 同款，字符串走共享字符串、空值不写单元格、日期格式码
/// <c>yyyy\-mm\-dd\ hh:mm:ss</c>，共用 E2E 的 <c>Workbook</c> 解析器零改动。方案 B（逐字节仿 Java：<c>inlineStr</c>、带样式的空白格、
/// <c>yyyy-MM-dd HH:mm:ss</c>）要同时放宽 E2E 的解析器，没有实现；保留枚举是为了以后加成员时调用方的签名不变。
/// </summary>
public enum ExcelWriteStyle
{
    /// <summary>共享字符串、空值不写单元格、日期格式码 <c>yyyy\-mm\-dd\ hh:mm:ss</c>。</summary>
    SharedStrings = 0,
}
