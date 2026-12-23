using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Itnum;

[ApiController]
[Tags("管理后台 - 数值查询演示")]
[Route("admin-api/infra/it-num")]
public sealed class ItNumController(IItNumService itNumService, ExcelExporter excel) : ControllerBase
{
    private static readonly IReadOnlyList<ExcelColumn<ItNumRespVO>> ExcelColumns =
    [
        ExcelColumn.LongText<ItNumRespVO>("编号", row => row.Id),
        ExcelColumn.Text<ItNumRespVO>("名字", row => row.Name),
        ExcelColumn.Number<ItNumRespVO>("数量", row => row.Qty),
        ExcelColumn.Number<ItNumRespVO>("库存", row => row.Stock),
        ExcelColumn.LongText<ItNumRespVO>("序号", row => row.Serial),
        ExcelColumn.Number<ItNumRespVO>("级别", row => row.Level),
        ExcelColumn.DecimalNumber<ItNumRespVO>("金额", row => row.Amount),
        ExcelColumn.DecimalNumber<ItNumRespVO>("价格", row => row.Price),
        ExcelColumn.DecimalNumber<ItNumRespVO>("成本", row => row.Cost),
        ExcelColumn.DecimalNumber<ItNumRespVO>("折扣", row => row.Discount),
        ExcelColumn.DecimalNumber<ItNumRespVO>("费用", row => row.Fee),
        ExcelColumn.DecimalNumber<ItNumRespVO>("得分", row => row.Score),
        ExcelColumn.DecimalNumber<ItNumRespVO>("重量", row => row.Weight),
        ExcelColumn.DecimalNumber<ItNumRespVO>("比例", row => row.Ratio),
        ExcelColumn.DecimalNumber<ItNumRespVO>("费率", row => row.Rate),
        ExcelColumn.DateTime<ItNumRespVO>("出生日期", row => row.Birthday?.ToDateTime(TimeOnly.MinValue)),
        ExcelColumn.DateTime<ItNumRespVO>("到访时间", row => row.VisitTime),
        ExcelColumn.DecimalNumber<ItNumRespVO>("得分范围", row => row.ScoreRange),
        ExcelColumn.DecimalNumber<ItNumRespVO>("费率范围", row => row.RateRange),
        ExcelColumn.Number<ItNumRespVO>("别名一", row => row.X1),
        ExcelColumn.DecimalNumber<ItNumRespVO>("别名价格", row => row.Price2),
        ExcelColumn.Number<ItNumRespVO>("别名X1", row => row.X12),
        ExcelColumn.DateTime<ItNumRespVO>("创建时间", row => row.CreateTime),
    ];

    [EndpointSummary("创建数值查询演示")]
    [HttpPost("create")]
    [PreAuthorize("infra:it-num:create")]
    public async Task<CommonResult<long>> CreateItNumAsync([FromBody] ItNumSaveReqVO createReqVO)
    {
        var id = await itNumService.CreateItNumAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [EndpointSummary("更新数值查询演示")]
    [HttpPut("update")]
    [PreAuthorize("infra:it-num:update")]
    public async Task<CommonResult<bool>> UpdateItNumAsync([FromBody] ItNumSaveReqVO updateReqVO)
    {
        await itNumService.UpdateItNumAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除数值查询演示")]
    [HttpDelete("delete")]
    [PreAuthorize("infra:it-num:delete")]
    public async Task<CommonResult<bool>> DeleteItNumAsync([RequestParam("id")] long id)
    {
        await itNumService.DeleteItNumAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除数值查询演示")]
    [HttpDelete("delete-list")]
    [PreAuthorize("infra:it-num:delete")]
    public async Task<CommonResult<bool>> DeleteItNumListAsync([RequestParam("ids")] LongList ids)
    {
        await itNumService.DeleteItNumListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得数值查询演示")]
    [HttpGet("get")]
    [PreAuthorize("infra:it-num:query")]
    public async Task<CommonResult<ItNumRespVO?>> GetItNumAsync([RequestParam("id")] long id) =>
        CommonResult.Success<ItNumRespVO?>(await itNumService.GetItNumAsync(HttpContext.GetTenantScope(), id));

    [EndpointSummary("获得数值查询演示分页")]
    [HttpGet("page")]
    [PreAuthorize("infra:it-num:query")]
    public async Task<CommonResult<PageResult<ItNumRespVO>>> GetItNumPageAsync([FromQueryObject] ItNumPageReqVO pageReqVO) =>
        CommonResult.Success(await itNumService.GetItNumPageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [EndpointSummary("导出数值查询演示 Excel")]
    [HttpGet("export-excel")]
    [PreAuthorize("infra:it-num:export")]
    [ApiAccessLog(OperateType = OperateType.Export)]
    public async Task<IActionResult> ExportItNumExcelAsync([FromQueryObject] ItNumPageReqVO request)
    {
        request.PageSize = PageParam.PageSizeNone;
        var rows = (await itNumService.GetItNumPageAsync(HttpContext.GetTenantScope(), request)).List;
        return excel.Download("数值查询演示.xls", "数据", ExcelColumns, rows);
    }
}
