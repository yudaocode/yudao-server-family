using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.Infra.Logger;

[ApiController]
[Route("admin-api/infra/api-error-log")]
public sealed class ApiErrorLogController(IApiErrorLogService apiErrorLogService) : ControllerBase
{
    [HttpPut("update-status")]
    [PreAuthorize("infra:api-error-log:update-status")]
    public async Task<CommonResult<bool>> UpdateApiErrorLogProcessAsync([RequestParam("id")] long id,
        [RequestParam("processStatus")] int processStatus)
    {
        await apiErrorLogService.UpdateApiErrorLogProcessAsync(HttpContext.GetTenantScope(), id, processStatus, HttpContext.GetLoginUserId());
        return CommonResult.Success(true);
    }

    [HttpGet("get")]
    [PreAuthorize("infra:api-error-log:query")]
    public async Task<CommonResult<ApiErrorLogRespVO?>> GetApiErrorLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<ApiErrorLogRespVO?>(await apiErrorLogService.GetApiErrorLogAsync(HttpContext.GetTenantScope(), id));

    [HttpGet("page")]
    [PreAuthorize("infra:api-error-log:query")]
    public async Task<CommonResult<PageResult<ApiErrorLogRespVO>>> GetApiErrorLogPageAsync([FromQueryObject] ApiErrorLogPageReqVO pageReqVO) =>
        CommonResult.Success(await apiErrorLogService.GetApiErrorLogPageAsync(HttpContext.GetTenantScope(), pageReqVO));
}
