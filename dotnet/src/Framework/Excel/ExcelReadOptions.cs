namespace Yudao.Framework.Excel;

/// <summary>
/// 读取时的内存上限。256 MiB 的 XML 全部物化成行会占数 GB，Java 也没有行数上限；这是 .NET 额外加的防护（设计文档 §8 第 4 项），
/// 超限按系统异常（<see cref="ExcelException"/>）。
/// </summary>
public sealed record ExcelReadOptions
{
    public static ExcelReadOptions Default { get; } = new();

    /// <summary>单个工作表的行数上限（xlsx 的工作表最多 1,048,576 行）。</summary>
    public int MaxRows { get; init; } = 1_048_576;

    /// <summary>所有工作表物化的单元格总数上限（行内按最大列号分配的格子都计入），CSV 同样适用。</summary>
    public int MaxCells { get; init; } = 5_000_000;
}
