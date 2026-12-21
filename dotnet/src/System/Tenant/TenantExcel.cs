using Yudao.Framework.Excel;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Tenant;

/// <summary>租户导出（TenantRespVO 的 <c>@ExcelProperty</c>）的列定义。</summary>
internal static class TenantExcel
{
    internal const string FileName = "租户.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<TenantRespVO>> Columns =
    [
        ExcelColumn.LongText<TenantRespVO>("租户编号", row => row.Id),
        ExcelColumn.Text<TenantRespVO>("租户名", row => row.Name),
        ExcelColumn.Text<TenantRespVO>("联系人", row => row.ContactName),
        ExcelColumn.Text<TenantRespVO>("联系手机", row => row.ContactMobile),
        ExcelColumn.Dict<TenantRespVO>("状态", DictTypeConstants.CommonStatus, row => row.Status),
        ExcelColumn.DateTime<TenantRespVO>("创建时间", row => row.CreateTime),
    ];
}
