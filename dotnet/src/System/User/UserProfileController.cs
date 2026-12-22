using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Web;

namespace Yudao.Module.System.User;

[ApiController]
[Tags("管理后台 - 用户个人中心")]
[Route("admin-api/system/user/profile")]
public sealed class UserProfileController(IUserService userService) : ControllerBase
{
    [EndpointSummary("获得登录用户信息")]
    [HttpGet("get")]
    public async Task<CommonResult<UserProfileRespVO>> GetUserProfileAsync() =>
        CommonResult.Success(await userService.GetUserProfileAsync(HttpContext.GetTenantScope(), HttpContext.GetRequiredLoginUser().Id));

    [EndpointSummary("修改用户个人信息")]
    [HttpPut("update")]
    public async Task<CommonResult<bool>> UpdateUserProfileAsync([FromBody] UserProfileUpdateReqVO reqVO)
    {
        await userService.UpdateUserProfileAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetRequiredLoginUser().Id, reqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("修改用户个人密码")]
    [HttpPut("update-password")]
    public async Task<CommonResult<bool>> UpdateUserProfilePasswordAsync([FromBody] UserProfileUpdatePasswordReqVO reqVO)
    {
        await userService.UpdateUserProfilePasswordAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetRequiredLoginUser().Id, reqVO);
        return CommonResult.Success(true);
    }
}
