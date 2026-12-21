namespace Yudao.Framework.Excel;

/// <summary>
/// 导入的一行数据，对应 Java 按表头文字匹配列后得到的一个 ExcelVO：列按表头文字取（表头去首尾空白，同名取第一列，列顺序无关，
/// 未知列忽略，缺列或空单元格为 null）。取值规则同 Rust <c>ExcelRow</c>、Go <c>excel.Row</c>。
/// </summary>
public sealed class ExcelRow
{
    private readonly IReadOnlyDictionary<string, int> _columns;
    private readonly ExcelCellValue[] _cells;

    internal ExcelRow(IReadOnlyDictionary<string, int> columns, ExcelCellValue[] cells)
    {
        _columns = columns;
        _cells = cells;
    }

    /// <summary>
    /// Java <c>String</c> 字段：文本原样，数值按 <c>BigDecimal#toPlainString</c>（整数不带小数点），布尔为 <c>true</c> 或 <c>false</c>；
    /// 空单元格为 null。
    /// </summary>
    public string? GetString(string header)
    {
        var cell = Cell(header);
        return cell.Kind switch
        {
            ExcelCellValueKind.String or ExcelCellValueKind.Bool => cell.Text,
            ExcelCellValueKind.Number => ExcelNumber.ToPlainString(cell.Text!),
            _ => null,
        };
    }

    /// <summary>
    /// 字典列的原文：只取文本单元格（Fesod <c>ReadCellData#getStringValue</c>，数值与布尔单元格得到 null）。
    /// </summary>
    public string? GetText(string header)
    {
        var cell = Cell(header);
        return cell.Kind == ExcelCellValueKind.String ? cell.Text : null;
    }

    /// <summary>
    /// Java <c>Long</c> 字段：数值取整数部分（<c>BigDecimal#longValue</c>），文本按 <c>Long#valueOf</c> 解析；空单元格为 null。
    /// 无法转换时抛 <see cref="ExcelException"/>：Fesod 抛 <c>ExcelDataConvertException</c>，整体失败、响应 code 500，不是逐行失败。
    /// </summary>
    public long? GetLong(string header)
    {
        var cell = Cell(header);
        switch (cell.Kind)
        {
            case ExcelCellValueKind.Empty:
                return null;
            case ExcelCellValueKind.Number:
                return ExcelNumber.ToLongValue(cell.Text!);
            case ExcelCellValueKind.String:
                if (long.TryParse(cell.Text, System.Globalization.NumberStyles.AllowLeadingSign,
                        System.Globalization.CultureInfo.InvariantCulture, out var value))
                {
                    return value;
                }
                throw new ExcelException($"Excel 列「{header}」的值({cell.Text}) 不能转换为 Long");
            default:
                throw new ExcelException($"Excel 列「{header}」的布尔值不能转换为 Long");
        }
    }

    private ExcelCellValue Cell(string header) =>
        _columns.TryGetValue(header, out var index) && index < _cells.Length ? _cells[index] : default;
}
