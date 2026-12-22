using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Social;

[ApiController]
[Tags("管理后台 - 社交用户")]
[Route("admin-api/system/social-user")]
public sealed class SocialUserController(ISocialUserService socialUserService) : ControllerBase
{
    /// <summary>社交绑定，使用 code 授权码；只要求登录。</summary>
    [EndpointSummary("社交绑定，使用 code 授权码")]
    [HttpPost("bind")]
    public async Task<CommonResult<bool>> SocialBindAsync([FromBody] SocialUserBindReqVO reqVO)
    {
        var (scope, user) = OwnTenant();
        await socialUserService.BindSocialUserAsync(scope, user.Id, user.Id, UserType.Admin, reqVO);
        return CommonResult.Success(true);
    }

    /// <summary>取消社交绑定；参数没有 @Valid。</summary>
    [EndpointSummary("取消社交绑定")]
    [HttpDelete("unbind")]
    public async Task<CommonResult<bool>> SocialUnbindAsync([FromBody] SocialUserUnbindReqVO reqVO)
    {
        var (scope, user) = OwnTenant();
        await socialUserService.UnbindSocialUserAsync(scope, user.Id, UserType.Admin, reqVO);
        return CommonResult.Success(true);
    }

    /// <summary>获得绑定社交用户列表（精简信息）。</summary>
    [EndpointSummary("获得绑定社交用户列表")]
    [HttpGet("get-bind-list")]
    public async Task<CommonResult<IReadOnlyList<SocialUserRespVO>>> GetBindSocialUserListAsync()
    {
        var (scope, user) = OwnTenant();
        return CommonResult.Success(await socialUserService.GetSocialUserListAsync(scope, user.Id, UserType.Admin));
    }

    [EndpointSummary("获得社交用户")]
    [HttpGet("get")]
    [PreAuthorize("system:social-user:query")]
    public async Task<CommonResult<SocialUserRespVO?>> GetSocialUserAsync([RequestParam("id")] long id) =>
        CommonResult.Success<SocialUserRespVO?>(await socialUserService.GetSocialUserAsync(HttpContext.GetTenantScope(), id));

    [EndpointSummary("获得社交用户分页")]
    [HttpGet("page")]
    [PreAuthorize("system:social-user:query")]
    public async Task<CommonResult<PageResult<SocialUserRespVO>>> GetSocialUserPageAsync([FromQueryObject] SocialUserPageReqVO pageVO) =>
        CommonResult.Success(await socialUserService.GetSocialUserPageAsync(HttpContext.GetTenantScope(), pageVO));

    /// <summary>
    /// 本人的绑定、解绑与绑定列表按登录用户自己的租户读写，不随 visit-tenant-id 切换（Java 这三个接口不在 ignore-visit-urls 里，访问其它租户时
    /// 会在目标租户写入或清理本人编号的绑定）。
    /// </summary>
    private (TenantScope Scope, LoginUser User) OwnTenant()
    {
        var scope = HttpContext.GetTenantScope();
        var user = HttpContext.GetRequiredLoginUser();
        return (scope.IsIgnore ? scope : TenantScope.Of(user.TenantId), user);
    }
}
