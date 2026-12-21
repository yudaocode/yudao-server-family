using System.Globalization;

namespace Yudao.Framework.Excel;

/// <summary>
/// 对应 Java <c>DictFrameworkUtils</c> 在 Excel 里的两个方向（<c>DictConvert</c>）：导出时按值找标签，导入时按标签找值。
/// 注册为 scoped：同一个请求内每种字典类型只读一次（Java 是 1 分钟的全局缓存，.NET 没有，见 dotnet/AGENTS.md 第 13 节）。
/// 导出先 <see cref="PreloadAsync"/> 预取列用到的字典类型，再同步生成字节（<see cref="ExcelExporter"/> 已经这样做）。
/// </summary>
public sealed class DictConverter(IDictDataSource source)
{
    private readonly Dictionary<string, IReadOnlyList<DictDataItem>> _cache = new(StringComparer.Ordinal);

    /// <summary>预取这些字典类型（已取过的不再读）。</summary>
    public async Task PreloadAsync(IEnumerable<string> dictTypes, CancellationToken cancellationToken = default)
    {
        foreach (var dictType in dictTypes)
        {
            await GetListAsync(dictType, cancellationToken).ConfigureAwait(false);
        }
    }

    /// <summary>
    /// <c>DictFrameworkUtils#parseDictDataLabel</c>：第一条值相同的数据的标签，找不到为空串。字典类型必须已经预取。
    /// </summary>
    public string ParseLabel(string dictType, string value)
    {
        if (!_cache.TryGetValue(dictType, out var list))
        {
            throw new InvalidOperationException($"字典类型 {dictType} 还没有预取，先调用 PreloadAsync");
        }
        foreach (var item in list)
        {
            if (string.Equals(item.Value, value, StringComparison.Ordinal))
            {
                return item.Label;
            }
        }
        return "";
    }

    /// <summary>
    /// <c>DictFrameworkUtils#parseDictDataValue</c>：第一条标签相同的数据（含停用项）的值；找不到为 null（Java 只打 error 日志，不报错，
    /// 行继续导入，字段为空）。
    /// </summary>
    public async Task<string?> ParseValueAsync(string dictType, string label, CancellationToken cancellationToken = default)
    {
        var list = await GetListAsync(dictType, cancellationToken).ConfigureAwait(false);
        foreach (var item in list)
        {
            if (string.Equals(item.Label, label, StringComparison.Ordinal))
            {
                return item.Value;
            }
        }
        return null;
    }

    /// <summary>
    /// <c>DictConvert#convertToJavaData</c>（Integer 字段）：按标签找到值再转成整数；标签为 null 或找不到为 null。
    /// 值不是整数时抛 <see cref="ExcelException"/>（Hutool Convert 抛异常，Java 按系统异常响应）。
    /// </summary>
    public async Task<int?> ParseIntAsync(string dictType, string? label, CancellationToken cancellationToken = default)
    {
        if (label is null)
        {
            return null;
        }
        var value = await ParseValueAsync(dictType, label, cancellationToken).ConfigureAwait(false);
        if (value is null)
        {
            return null;
        }
        if (!int.TryParse(value, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var result))
        {
            throw new ExcelException($"字典 {dictType} 的值 {value} 不能转换为 Integer");
        }
        return result;
    }

    private async Task<IReadOnlyList<DictDataItem>> GetListAsync(string dictType, CancellationToken cancellationToken)
    {
        if (_cache.TryGetValue(dictType, out var cached))
        {
            return cached;
        }
        var list = await source.GetDictDataListAsync(dictType, cancellationToken).ConfigureAwait(false);
        _cache[dictType] = list;
        return list;
    }
}
