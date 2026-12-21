using System.Globalization;
using Yudao.Framework.Web.Json;

namespace Yudao.Framework.Excel;

/// <summary>
/// 一列的定义，对应 Java RespVO 上的 <c>@ExcelProperty</c>（表头）与转换器：表头文字、从一行数据取出单元格的方法，字典列还带字典类型
/// （导出前由 <see cref="ExcelExporter"/> 预取）。列的顺序就是表头的顺序。用 <see cref="ExcelColumn"/> 的工厂方法创建。
/// </summary>
/// <typeparam name="T">一行数据的类型，通常是 RespVO。</typeparam>
public sealed class ExcelColumn<T>
{
    private readonly Func<T, DictConverter, ExcelCell> _selector;

    internal ExcelColumn(string header, string? dictType, Func<T, DictConverter, ExcelCell> selector)
    {
        Header = header;
        DictType = dictType;
        _selector = selector;
    }

    /// <summary>表头文字。</summary>
    public string Header { get; }

    /// <summary>字典列的字典类型；不是字典列为 null。</summary>
    public string? DictType { get; }

    /// <summary>取这一行在本列的单元格。字典列要求 <paramref name="dicts"/> 已经预取过 <see cref="DictType"/>。</summary>
    public ExcelCell GetCell(T row, DictConverter dicts) => _selector(row, dicts);
}

/// <summary>
/// <see cref="ExcelColumn{T}"/> 的工厂方法，按 Java 字段类型选：String 用 <see cref="Text{T}"/>，Long 用 <see cref="LongText{T}"/>，
/// Integer 用 <see cref="Number{T}"/>，LocalDateTime 用 <see cref="DateTime{T}"/>，带 <c>@DictFormat</c> 与 DictConvert 的字段按字段类型用
/// <c>Dict*</c>，JsonConvert 的字段用 <see cref="Json{T}"/>。值为 null 的字段一律不写单元格（不进转换器）。
/// </summary>
public static class ExcelColumn
{
    /// <summary>String：文本。</summary>
    public static ExcelColumn<T> Text<T>(string header, Func<T, string?> value) =>
        new(header, null, (row, _) => ExcelCell.OfText(value(row)));

    /// <summary>Long：写成文本（LongStringConverter）。</summary>
    public static ExcelColumn<T> LongText<T>(string header, Func<T, long?> value) =>
        new(header, null, (row, _) => ExcelCell.OfLong(value(row)));

    /// <summary>Java Integer：数值单元格（<c>&lt;v&gt;</c> 是十进制整数文字）。</summary>
    public static ExcelColumn<T> Number<T>(string header, Func<T, long?> value) =>
        new(header, null, (row, _) => ExcelCell.OfInteger(value(row)));

    public static ExcelColumn<T> DecimalNumber<T>(string header, Func<T, decimal?> value) =>
        new(header, null, (row, _) => ExcelCell.OfDecimal(value(row)));

    public static ExcelColumn<T> Boolean<T>(string header, Func<T, bool?> value) =>
        new(header, null, (row, _) => ExcelCell.OfBoolean(value(row)));

    /// <summary>MultiDictConvert：忽略空项；有一项找不到标签时整格为空串。</summary>
    public static ExcelColumn<T> MultiDict<T, TValue>(string header, string dictType, Func<T, IEnumerable<TValue>?> value) =>
        new(header, dictType, (row, dicts) =>
        {
            if (value(row) is not { } values)
            {
                return ExcelCell.Empty;
            }
            var labels = new List<string>();
            foreach (var item in values)
            {
                var text = Convert.ToString(item, CultureInfo.InvariantCulture)?.Trim();
                if (string.IsNullOrEmpty(text))
                {
                    continue;
                }
                var label = dicts.ParseLabel(dictType, text);
                if (label.Length == 0)
                {
                    return ExcelCell.OfText("");
                }
                labels.Add(label);
            }
            return ExcelCell.OfText(string.Join("、", labels));
        });

    /// <summary>LocalDateTime：日期，按墙上时间写入。</summary>
    public static ExcelColumn<T> DateTime<T>(string header, Func<T, DateTime?> value) =>
        new(header, null, (row, _) => ExcelCell.OfDateTime(value(row)));

    /// <summary>JsonConvert：字段值已经是 yudao ObjectMapper 写出的 JSON 文本（<see cref="JsonValue.ToJson"/>）。</summary>
    public static ExcelColumn<T> Json<T>(string header, Func<T, JsonValue?> value) =>
        new(header, null, (row, _) => ExcelCell.OfText(value(row)?.ToJson()));

    /// <summary>
    /// DictConvert（整数字段，如 Integer、Long）：按 <c>String#valueOf</c> 的值找第一条同值字典数据的标签，找不到写空串文本，值为 null 不写。
    /// </summary>
    public static ExcelColumn<T> Dict<T>(string header, string dictType, Func<T, long?> value) =>
        DictColumn<T>(header, dictType, row => value(row)?.ToString(CultureInfo.InvariantCulture));

    public static ExcelColumn<T> DictDate<T>(string header, string dictType, Func<T, DateOnly?> value) =>
        DictColumn<T>(header, dictType, row => value(row)?.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture));

    public static ExcelColumn<T> DictDateTime<T>(string header, string dictType, Func<T, DateTime?> value) =>
        DictColumn<T>(header, dictType, row => value(row) is { } time ? JavaDateTimeText.ToLocalDateTimeString(time) : null);

    public static ExcelColumn<T> DictDecimal<T>(string header, string dictType, Func<T, decimal?> value) =>
        DictColumn<T>(header, dictType, row => value(row)?.ToString(CultureInfo.InvariantCulture));

    /// <summary>DictConvert（String 字段）。</summary>
    public static ExcelColumn<T> DictText<T>(string header, string dictType, Func<T, string?> value) =>
        DictColumn(header, dictType, value);

    /// <summary>DictConvert（Boolean 字段）：按 <c>String#valueOf</c> 是 <c>true</c> 或 <c>false</c>。</summary>
    public static ExcelColumn<T> DictBool<T>(string header, string dictType, Func<T, bool?> value) =>
        DictColumn<T>(header, dictType, row => value(row) is { } flag ? (flag ? "true" : "false") : null);

    private static ExcelColumn<T> DictColumn<T>(string header, string dictType, Func<T, string?> value) =>
        new(header, dictType, (row, dicts) =>
            value(row) is { } text ? ExcelCell.OfText(dicts.ParseLabel(dictType, text)) : ExcelCell.Empty);
}
