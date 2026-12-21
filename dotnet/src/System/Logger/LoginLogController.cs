using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Logger;

[ApiController]
[Route("admin-api/system/login-log")]
public sealed class LoginLogController(ILoginLogService loginLogService, ExcelExporter excel) : ControllerBase
{
    [HttpGet("get")]
    [PreAuthorize("system:login-log:query")]
    public async Task<CommonResult<LoginLogRespVO?>> GetLoginLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<LoginLogRespVO?>(await loginLogService.GetLoginLogAsync(HttpContext.GetTenantScope(), id));

    [HttpGet("page")]
    [PreAuthorize("system:login-log:query")]
    public async Task<CommonResult<PageResult<LoginLogRespVO>>> PageLoginLogAsync([FromQueryObject] LoginLogPageReqVO pageReqVO) =>
        CommonResult.Success(await loginLogService.GetLoginLogPageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [HttpGet("export-excel")]
    [PreAuthorize("system:login-log:export")]
    public async Task<IActionResult> ExportLoginLogAsync([FromQueryObject] LoginLogPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await loginLogService.GetLoginLogPageAsync(HttpContext.GetTenantScope(), exportReqVO)).List;
        return excel.Download(LoginLogExcel.FileName, LoginLogExcel.SheetName, LoginLogExcel.Columns, list);
    }
}
