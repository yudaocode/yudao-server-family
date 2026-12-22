using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;

namespace Yudao.Module.System.Ip;

[ApiController]
[Tags("用户 App - 地区")]
[Route("app-api/system/area")]
public sealed class AppAreaController : ControllerBase
{
    /// <summary>
    /// Java AppAreaController#getAreaTree：<c>@PermitAll</c>，仍经 TenantSecurityWebFilter 要求租户标识；带管理员令牌时用户类型不符返回 403。
    /// </summary>
    [EndpointSummary("获得地区树")]
    [HttpGet("tree")]
    [PermitAll]
    public CommonResult<List<AreaNodeRespVO>> GetAreaTree() => CommonResult.Success(AreaController.ChinaTree());
}
