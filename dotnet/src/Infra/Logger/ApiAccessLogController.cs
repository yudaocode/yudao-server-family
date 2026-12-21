using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Logger;

[ApiController]
[Route("admin-api/infra/api-access-log")]
public sealed class ApiAccessLogController(IApiAccessLogService apiAccessLogService, ExcelExporter excel) : ControllerBase
{
    [HttpGet("get")]
    [PreAuthorize("infra:api-access-log:query")]
    public async Task<CommonResult<ApiAccessLogRespVO?>> GetApiAccessLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<ApiAccessLogRespVO?>(await apiAccessLogService.GetApiAccessLogAsync(HttpContext.GetTenantScope(), id));

    [HttpGet("page")]
    [PreAuthorize("infra:api-access-log:query")]
    public async Task<CommonResult<PageResult<ApiAccessLogRespVO>>> GetApiAccessLogPageAsync([FromQueryObject] ApiAccessLogPageReqVO pageReqVO) =>
        CommonResult.Success(await apiAccessLogService.GetApiAccessLogPageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [HttpGet("export-excel")]
    [PreAuthorize("infra:api-access-log:export")]
    public async Task<IActionResult> ExportApiAccessLogExcelAsync([FromQueryObject] ApiAccessLogPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await apiAccessLogService.GetApiAccessLogPageAsync(HttpContext.GetTenantScope(), exportReqVO)).List;
        return excel.Download(ApiAccessLogExcel.FileName, ApiAccessLogExcel.SheetName, ApiAccessLogExcel.Columns, list);
    }
}
