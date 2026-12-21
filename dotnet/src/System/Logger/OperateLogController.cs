using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Logger;

[ApiController]
[Route("admin-api/system/operate-log")]
public sealed class OperateLogController(IOperateLogService operateLogService, ExcelExporter excel) : ControllerBase
{
    [HttpGet("get")]
    [PreAuthorize("system:operate-log:query")]
    public async Task<CommonResult<OperateLogRespVO?>> GetOperateLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<OperateLogRespVO?>(await operateLogService.GetOperateLogAsync(HttpContext.GetTenantScope(), id));

    [HttpGet("page")]
    [PreAuthorize("system:operate-log:query")]
    public async Task<CommonResult<PageResult<OperateLogRespVO>>> PageOperateLogAsync([FromQueryObject] OperateLogPageReqVO pageReqVO) =>
        CommonResult.Success(await operateLogService.GetOperateLogPageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [HttpGet("export-excel")]
    [PreAuthorize("system:operate-log:export")]
    public async Task<IActionResult> ExportOperateLogAsync([FromQueryObject] OperateLogPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await operateLogService.GetOperateLogPageAsync(HttpContext.GetTenantScope(), exportReqVO)).List;
        return excel.Download(OperateLogExcel.FileName, OperateLogExcel.SheetName, OperateLogExcel.Columns, list);
    }
}
