using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Logger;

[ApiController]
[Tags("管理后台 - API 错误日志")]
[Route("admin-api/infra/api-error-log")]
public sealed class ApiErrorLogController(IApiErrorLogService apiErrorLogService, ExcelExporter excel) : ControllerBase
{
    [EndpointSummary("更新 API 错误日志的状态")]
    [HttpPut("update-status")]
    [PreAuthorize("infra:api-error-log:update-status")]
    public async Task<CommonResult<bool>> UpdateApiErrorLogProcessAsync([RequestParam("id")] long id,
        [RequestParam("processStatus")] int processStatus)
    {
        await apiErrorLogService.UpdateApiErrorLogProcessAsync(HttpContext.GetTenantScope(), id, processStatus, HttpContext.GetLoginUserId());
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得 API 错误日志")]
    [HttpGet("get")]
    [PreAuthorize("infra:api-error-log:query")]
    public async Task<CommonResult<ApiErrorLogRespVO?>> GetApiErrorLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<ApiErrorLogRespVO?>(await apiErrorLogService.GetApiErrorLogAsync(HttpContext.GetTenantScope(), id));

    [EndpointSummary("获得 API 错误日志分页")]
    [HttpGet("page")]
    [PreAuthorize("infra:api-error-log:query")]
    public async Task<CommonResult<PageResult<ApiErrorLogRespVO>>> GetApiErrorLogPageAsync([FromQueryObject] ApiErrorLogPageReqVO pageReqVO) =>
        CommonResult.Success(await apiErrorLogService.GetApiErrorLogPageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [EndpointSummary("导出 API 错误日志 Excel")]
    [HttpGet("export-excel")]
    [PreAuthorize("infra:api-error-log:export")]
    public async Task<IActionResult> ExportApiErrorLogExcelAsync([FromQueryObject] ApiErrorLogPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await apiErrorLogService.GetApiErrorLogPageAsync(HttpContext.GetTenantScope(), exportReqVO)).List;
        return excel.Download(ApiErrorLogExcel.FileName, ApiErrorLogExcel.SheetName, ApiErrorLogExcel.Columns, list);
    }
}
