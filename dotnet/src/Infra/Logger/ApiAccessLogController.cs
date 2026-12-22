using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Logger;

[ApiController]
[Tags("管理后台 - API 访问日志")]
[Route("admin-api/infra/api-access-log")]
public sealed class ApiAccessLogController(IApiAccessLogService apiAccessLogService, ExcelExporter excel) : ControllerBase
{
    [EndpointSummary("获得 API 访问日志")]
    [HttpGet("get")]
    [PreAuthorize("infra:api-access-log:query")]
    public async Task<CommonResult<ApiAccessLogRespVO?>> GetApiAccessLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<ApiAccessLogRespVO?>(await apiAccessLogService.GetApiAccessLogAsync(HttpContext.GetTenantScope(), id));

    [EndpointSummary("获得API 访问日志分页")]
    [HttpGet("page")]
    [PreAuthorize("infra:api-access-log:query")]
    public async Task<CommonResult<PageResult<ApiAccessLogRespVO>>> GetApiAccessLogPageAsync([FromQueryObject] ApiAccessLogPageReqVO pageReqVO) =>
        CommonResult.Success(await apiAccessLogService.GetApiAccessLogPageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [EndpointSummary("导出API 访问日志 Excel")]
    [HttpGet("export-excel")]
    [PreAuthorize("infra:api-access-log:export")]
    public async Task<IActionResult> ExportApiAccessLogExcelAsync([FromQueryObject] ApiAccessLogPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await apiAccessLogService.GetApiAccessLogPageAsync(HttpContext.GetTenantScope(), exportReqVO)).List;
        return excel.Download(ApiAccessLogExcel.FileName, ApiAccessLogExcel.SheetName, ApiAccessLogExcel.Columns, list);
    }
}
