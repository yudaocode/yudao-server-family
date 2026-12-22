using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Logger;

[ApiController]
[Tags("管理后台 - 登录日志")]
[Route("admin-api/system/login-log")]
public sealed class LoginLogController(ILoginLogService loginLogService, ExcelExporter excel) : ControllerBase
{
    [EndpointSummary("获得登录日志")]
    [HttpGet("get")]
    [PreAuthorize("system:login-log:query")]
    public async Task<CommonResult<LoginLogRespVO?>> GetLoginLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<LoginLogRespVO?>(await loginLogService.GetLoginLogAsync(HttpContext.GetTenantScope(), id));

    [EndpointSummary("获得登录日志分页列表")]
    [HttpGet("page")]
    [PreAuthorize("system:login-log:query")]
    public async Task<CommonResult<PageResult<LoginLogRespVO>>> PageLoginLogAsync([FromQueryObject] LoginLogPageReqVO pageReqVO) =>
        CommonResult.Success(await loginLogService.GetLoginLogPageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [EndpointSummary("导出登录日志 Excel")]
    [HttpGet("export-excel")]
    [PreAuthorize("system:login-log:export")]
    public async Task<IActionResult> ExportLoginLogAsync([FromQueryObject] LoginLogPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await loginLogService.GetLoginLogPageAsync(HttpContext.GetTenantScope(), exportReqVO)).List;
        return excel.Download(LoginLogExcel.FileName, LoginLogExcel.SheetName, LoginLogExcel.Columns, list);
    }
}
