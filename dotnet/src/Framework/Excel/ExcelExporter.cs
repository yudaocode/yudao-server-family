using Microsoft.AspNetCore.Mvc;

namespace Yudao.Framework.Excel;

/// <summary>
/// 导出入口，对应 Java <c>ExcelUtils#write(response, filename, sheetName, head, data)</c>：先异步预取列里用到的字典类型，再同步生成字节。
/// 注册为 scoped（见 <see cref="ExcelServiceCollectionExtensions.AddExcel"/>），字典缓存随请求结束。
/// 数据由调用方查好（导出统一用同一个分页查询并把 pageSize 改成 -1 取全量，校验在改之前），这里不碰数据库。
/// </summary>
public sealed class ExcelExporter(DictConverter dicts)
{
    /// <summary>
    /// 生成 xlsx 字节：一个工作表 <paramref name="sheetName"/>，第一行是各列的表头，之后每个元素一行。
    /// </summary>
    public async Task<byte[]> BuildAsync<T>(
        string sheetName,
        IReadOnlyList<ExcelColumn<T>> columns,
        IEnumerable<T> rows,
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(columns);
        ArgumentNullException.ThrowIfNull(rows);
        await dicts.PreloadAsync(columns.Select(column => column.DictType).OfType<string>().Distinct(StringComparer.Ordinal), cancellationToken)
            .ConfigureAwait(false);
        var headers = columns.Select(column => column.Header).ToList();
        var cells = new List<ExcelCell[]>();
        foreach (var row in rows)
        {
            var line = new ExcelCell[columns.Count];
            for (var i = 0; i < line.Length; i++)
            {
                line[i] = columns[i].GetCell(row, dicts);
            }
            cells.Add(line);
        }
        return XlsxWriter.Write(sheetName, headers, cells);
    }

    /// <summary>
    /// 下载响应：<paramref name="filename"/> 带 <c>.xls</c> 后缀（Java 原样），响应头见 <see cref="ExcelResults"/>。HEAD 请求不生成文件。
    /// </summary>
    public IActionResult Download<T>(
        string filename, string sheetName, IReadOnlyList<ExcelColumn<T>> columns, IEnumerable<T> rows) =>
        ExcelResults.Download(filename, token => BuildAsync(sheetName, columns, rows, token));
}
