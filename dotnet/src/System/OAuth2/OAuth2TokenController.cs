using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Auth;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.OAuth2;

[ApiController]
[Tags("管理后台 - OAuth2.0 令牌")]
[Route("admin-api/system/oauth2-token")]
public sealed class OAuth2TokenController(IOAuth2TokenService oauth2TokenService, IAuthService authService) : ControllerBase
{
    [EndpointSummary("获得访问令牌分页")]
    [HttpGet("page")]
    [PreAuthorize("system:oauth2-token:page")]
    public async Task<CommonResult<PageResult<OAuth2AccessTokenRespVO>>> GetAccessTokenPageAsync(
        [FromQueryObject] OAuth2AccessTokenPageReqVO reqVO) =>
        CommonResult.Success(await oauth2TokenService.GetAccessTokenPageAsync(HttpContext.GetTenantScope(), reqVO));

    /// <summary>删除访问令牌：照 Java 走 AdminAuthService#logout，登出日志类型为 LOGOUT_DELETE（202）；令牌不存在照常成功。</summary>
    [EndpointSummary("删除访问令牌")]
    [HttpDelete("delete")]
    [PreAuthorize("system:oauth2-token:delete")]
    public async Task<CommonResult<bool>> DeleteAccessTokenAsync([RequestParam("accessToken")] string accessToken)
    {
        await authService.LogoutAsync(HttpContext.GetTenantScope(), ClientOf(), accessToken, LoginLogType.LogoutDelete);
        return CommonResult.Success(true);
    }

    /// <summary>批量删除：逐个登出，前面的删除不因后面的失败回滚（同 Java，没有事务）。</summary>
    [EndpointSummary("批量删除访问令牌")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:oauth2-token:delete")]
    public async Task<CommonResult<bool>> DeleteAccessTokenListAsync([RequestParam("accessTokens")] List<string> accessTokens)
    {
        var scope = HttpContext.GetTenantScope();
        var client = ClientOf();
        foreach (var accessToken in accessTokens)
        {
            await authService.LogoutAsync(scope, client, accessToken, LoginLogType.LogoutDelete);
        }
        return CommonResult.Success(true);
    }

    private AuthClient ClientOf() =>
        new(HttpContext.GetClientIp(), HttpContext.GetUserAgent(), HttpContext.GetLoginUser()?.Id);
}
