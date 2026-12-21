using Yudao.Framework.Excel;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Dict;

/// <summary>字典类型导出（DictTypeRespVO 的 <c>@ExcelProperty</c>）的列定义。</summary>
internal static class DictTypeExcel
{
    internal const string FileName = "字典类型.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<DictTypeRespVO>> Columns =
    [
        ExcelColumn.LongText<DictTypeRespVO>("字典主键", row => row.Id),
        ExcelColumn.Text<DictTypeRespVO>("字典名称", row => row.Name),
        ExcelColumn.Text<DictTypeRespVO>("字典类型", row => row.Type),
        ExcelColumn.Dict<DictTypeRespVO>("状态", DictTypeConstants.CommonStatus, row => row.Status),
    ];
}

/// <summary>字典数据导出（DictDataRespVO 的 <c>@ExcelProperty</c>）的列定义。</summary>
internal static class DictDataExcel
{
    internal const string FileName = "字典数据.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<DictDataRespVO>> Columns =
    [
        ExcelColumn.LongText<DictDataRespVO>("字典编码", row => row.Id),
        ExcelColumn.Number<DictDataRespVO>("字典排序", row => row.Sort),
        ExcelColumn.Text<DictDataRespVO>("字典标签", row => row.Label),
        ExcelColumn.Text<DictDataRespVO>("字典键值", row => row.Value),
        ExcelColumn.Text<DictDataRespVO>("字典类型", row => row.DictType),
        ExcelColumn.Dict<DictDataRespVO>("状态", DictTypeConstants.CommonStatus, row => row.Status),
    ];
}
