using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;

namespace Yudao.Module.System.Ip;

[ApiController]
[Route("app-api/system/area")]
public sealed class AppAreaController : ControllerBase
{
    /// <summary>
    /// Java AppAreaController#getAreaTree：<c>@PermitAll</c>，仍经 TenantSecurityWebFilter 要求租户标识；带管理员令牌时用户类型不符返回 403。
    /// </summary>
    [HttpGet("tree")]
    [PermitAll]
    public CommonResult<List<AreaNodeRespVO>> GetAreaTree() => CommonResult.Success(AreaController.ChinaTree());
}
