using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Web;

namespace Yudao.Module.System.User;

[ApiController]
[Route("admin-api/system/user/profile")]
public sealed class UserProfileController(IUserService userService) : ControllerBase
{
    [HttpGet("get")]
    public async Task<CommonResult<UserProfileRespVO>> GetUserProfileAsync() =>
        CommonResult.Success(await userService.GetUserProfileAsync(HttpContext.GetTenantScope(), HttpContext.GetRequiredLoginUser().Id));

    [HttpPut("update")]
    public async Task<CommonResult<bool>> UpdateUserProfileAsync([FromBody] UserProfileUpdateReqVO reqVO)
    {
        await userService.UpdateUserProfileAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetRequiredLoginUser().Id, reqVO);
        return CommonResult.Success(true);
    }

    [HttpPut("update-password")]
    public async Task<CommonResult<bool>> UpdateUserProfilePasswordAsync([FromBody] UserProfileUpdatePasswordReqVO reqVO)
    {
        await userService.UpdateUserProfilePasswordAsync(HttpContext.GetTenantScope(), await HttpContext.GetDataScopeAsync(),
            HttpContext.GetRequiredLoginUser().Id, reqVO);
        return CommonResult.Success(true);
    }
}
