using Yudao.Framework.Excel;
using Yudao.Module.Infra.Enums;

namespace Yudao.Module.Infra.Config;

/// <summary>参数配置导出（ConfigRespVO 的 <c>@ExcelProperty</c>）的列定义；是否可见是 Boolean，按 <c>String#valueOf</c> 找字典标签。</summary>
internal static class ConfigExcel
{
    internal const string FileName = "参数配置.xls";

    internal const string SheetName = "数据";

    internal static readonly IReadOnlyList<ExcelColumn<ConfigRespVO>> Columns =
    [
        ExcelColumn.LongText<ConfigRespVO>("参数配置序号", row => row.Id),
        ExcelColumn.Text<ConfigRespVO>("参数分类", row => row.Category),
        ExcelColumn.Text<ConfigRespVO>("参数名称", row => row.Name),
        ExcelColumn.Text<ConfigRespVO>("参数键名", row => row.Key),
        ExcelColumn.Text<ConfigRespVO>("参数键值", row => row.Value),
        ExcelColumn.Dict<ConfigRespVO>("参数类型", DictTypeConstants.ConfigType, row => row.Type),
        ExcelColumn.DictBool<ConfigRespVO>("是否可见", DictTypeConstants.BooleanString, row => row.Visible),
        ExcelColumn.Text<ConfigRespVO>("备注", row => row.Remark),
        ExcelColumn.DateTime<ConfigRespVO>("创建时间", row => row.CreateTime),
    ];
}
