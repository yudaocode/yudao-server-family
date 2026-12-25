namespace Yudao.Framework.Excel;

/// <summary>读到的单元格的种类。</summary>
internal enum ExcelCellValueKind
{
    Empty = 0,
    String,
    Number,
    Bool,
}

/// <summary>
/// 读到的一个单元格。字符串已按 <c>String#trim</c> 去首尾空白（Fesod autoTrim），工作表里去完为空等同空单元格；数值保留 <c>&lt;v&gt;</c> 原文；
/// 布尔为 <c>true</c> 或 <c>false</c>。
/// </summary>
internal readonly record struct ExcelCellValue(ExcelCellValueKind Kind, string? Text);
