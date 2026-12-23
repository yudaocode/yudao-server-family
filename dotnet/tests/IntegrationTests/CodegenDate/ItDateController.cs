using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Itdate;

[ApiController]
[Tags("管理后台 - 日期查询演示")]
[Route("admin-api/infra/it-date")]
public sealed class ItDateController(IItDateService itDateService, ExcelExporter excel) : ControllerBase
{
    private static readonly IReadOnlyList<ExcelColumn<ItDateRespVO>> ExcelColumns =
    [
        ExcelColumn.LongText<ItDateRespVO>("编号", row => row.Id),
        ExcelColumn.Text<ItDateRespVO>("名字", row => row.Name),
        ExcelColumn.DateTime<ItDateRespVO>("出生日期", row => row.Birthday?.ToDateTime(TimeOnly.MinValue)),
        ExcelColumn.DateTime<ItDateRespVO>("到访日期", row => row.VisitDate?.ToDateTime(TimeOnly.MinValue)),
        ExcelColumn.DateTime<ItDateRespVO>("到访时间", row => row.VisitTime),
        ExcelColumn.DateTime<ItDateRespVO>("创建时间", row => row.CreateTime),
    ];

    [EndpointSummary("创建日期查询演示")]
    [HttpPost("create")]
    [PreAuthorize("infra:it-date:create")]
    public async Task<CommonResult<long>> CreateItDateAsync([FromBody] ItDateSaveReqVO createReqVO)
    {
        var id = await itDateService.CreateItDateAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [EndpointSummary("更新日期查询演示")]
    [HttpPut("update")]
    [PreAuthorize("infra:it-date:update")]
    public async Task<CommonResult<bool>> UpdateItDateAsync([FromBody] ItDateSaveReqVO updateReqVO)
    {
        await itDateService.UpdateItDateAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除日期查询演示")]
    [HttpDelete("delete")]
    [PreAuthorize("infra:it-date:delete")]
    public async Task<CommonResult<bool>> DeleteItDateAsync([RequestParam("id")] long id)
    {
        await itDateService.DeleteItDateAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除日期查询演示")]
    [HttpDelete("delete-list")]
    [PreAuthorize("infra:it-date:delete")]
    public async Task<CommonResult<bool>> DeleteItDateListAsync([RequestParam("ids")] LongList ids)
    {
        await itDateService.DeleteItDateListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得日期查询演示")]
    [HttpGet("get")]
    [PreAuthorize("infra:it-date:query")]
    public async Task<CommonResult<ItDateRespVO?>> GetItDateAsync([RequestParam("id")] long id) =>
        CommonResult.Success<ItDateRespVO?>(await itDateService.GetItDateAsync(HttpContext.GetTenantScope(), id));

    [EndpointSummary("获得日期查询演示分页")]
    [HttpGet("page")]
    [PreAuthorize("infra:it-date:query")]
    public async Task<CommonResult<PageResult<ItDateRespVO>>> GetItDatePageAsync([FromQueryObject] ItDatePageReqVO pageReqVO) =>
        CommonResult.Success(await itDateService.GetItDatePageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [EndpointSummary("导出日期查询演示 Excel")]
    [HttpGet("export-excel")]
    [PreAuthorize("infra:it-date:export")]
    [ApiAccessLog(OperateType = OperateType.Export)]
    public async Task<IActionResult> ExportItDateExcelAsync([FromQueryObject] ItDatePageReqVO request)
    {
        request.PageSize = PageParam.PageSizeNone;
        var rows = (await itDateService.GetItDatePageAsync(HttpContext.GetTenantScope(), request)).List;
        return excel.Download("日期查询演示.xls", "数据", ExcelColumns, rows);
    }
}
