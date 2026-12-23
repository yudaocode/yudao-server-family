using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Module.System.User;

namespace Yudao.Module.System.OAuth2;

[ApiController]
[Tags("管理后台 - OAuth2.0 用户")]
[Route("admin-api/system/oauth2/user")]
public sealed class OAuth2UserController(IUserService userService) : ControllerBase
{
    [EndpointSummary("获得用户基本信息")]
    [HttpGet("get")]
    [PreAuthorizeScope("user.read")]
    public async Task<CommonResult<OAuth2UserInfoRespVO>> GetUserInfoAsync() =>
        CommonResult.Success(await userService.GetOAuth2UserInfoAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetRequiredLoginUser().Id));

    /// <summary>复用个人中心的更新，不能改头像。</summary>
    [EndpointSummary("更新用户基本信息")]
    [HttpPut("update")]
    [PreAuthorizeScope("user.write")]
    public async Task<CommonResult<bool>> UpdateUserInfoAsync([FromBody] OAuth2UserUpdateReqVO reqVO)
    {
        await userService.UpdateUserProfileAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetRequiredLoginUser().Id,
            new UserProfileUpdateReqVO { Nickname = reqVO.Nickname, Email = reqVO.Email, Mobile = reqVO.Mobile, Sex = reqVO.Sex });
        return CommonResult.Success(true);
    }
}
