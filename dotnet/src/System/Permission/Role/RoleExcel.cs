using Yudao.Framework.Excel;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Permission.Role;

/// <summary>角色导出（RoleRespVO 的 <c>@ExcelProperty</c>）的列定义。</summary>
internal static class RoleExcel
{
    internal const string FileName = "角色数据.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<RoleRespVO>> Columns =
    [
        ExcelColumn.LongText<RoleRespVO>("角色序号", row => row.Id),
        ExcelColumn.Text<RoleRespVO>("角色名称", row => row.Name),
        ExcelColumn.Text<RoleRespVO>("角色标志", row => row.Code),
        ExcelColumn.Number<RoleRespVO>("角色排序", row => row.Sort),
        ExcelColumn.Dict<RoleRespVO>("角色状态", DictTypeConstants.CommonStatus, row => row.Status),
        ExcelColumn.Dict<RoleRespVO>("数据范围", DictTypeConstants.DataScope, row => row.DataScope),
    ];
}
