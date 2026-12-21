using Yudao.Framework.Excel;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Post;

/// <summary>岗位导出（PostRespVO 的 <c>@ExcelProperty</c>）的列定义。</summary>
internal static class PostExcel
{
    internal const string FileName = "岗位数据.xls";

    internal const string SheetName = "岗位列表";

    internal static readonly IReadOnlyList<ExcelColumn<PostRespVO>> Columns =
    [
        ExcelColumn.LongText<PostRespVO>("岗位序号", row => row.Id),
        ExcelColumn.Text<PostRespVO>("岗位名称", row => row.Name),
        ExcelColumn.Text<PostRespVO>("岗位编码", row => row.Code),
        ExcelColumn.Number<PostRespVO>("岗位排序", row => row.Sort),
        ExcelColumn.Dict<PostRespVO>("状态", DictTypeConstants.CommonStatus, row => row.Status),
    ];
}
