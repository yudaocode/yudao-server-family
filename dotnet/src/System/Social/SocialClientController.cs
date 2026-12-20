using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Social;

[ApiController]
[Route("admin-api/system/social-client")]
public sealed class SocialClientController(ISocialClientService socialClientService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("system:social-client:create")]
    public async Task<CommonResult<long>> CreateSocialClientAsync([FromBody] SocialClientSaveReqVO createReqVO) =>
        CommonResult.Success(await socialClientService.CreateSocialClientAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(),
            createReqVO));

    [HttpPut("update")]
    [PreAuthorize("system:social-client:update")]
    public async Task<CommonResult<bool>> UpdateSocialClientAsync([FromBody] SocialClientSaveReqVO updateReqVO)
    {
        await socialClientService.UpdateSocialClientAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("system:social-client:delete")]
    public async Task<CommonResult<bool>> DeleteSocialClientAsync([RequestParam("id")] long id)
    {
        await socialClientService.DeleteSocialClientAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("system:social-client:delete")]
    public async Task<CommonResult<bool>> DeleteSocialClientListAsync([RequestParam("ids")] LongList ids)
    {
        await socialClientService.DeleteSocialClientListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("get")]
    [PreAuthorize("system:social-client:query")]
    public async Task<CommonResult<SocialClientRespVO?>> GetSocialClientAsync([RequestParam("id")] long id) =>
        CommonResult.Success<SocialClientRespVO?>(await socialClientService.GetSocialClientAsync(HttpContext.GetTenantScope(), id));

    [HttpGet("page")]
    [PreAuthorize("system:social-client:query")]
    public async Task<CommonResult<PageResult<SocialClientRespVO>>> GetSocialClientPageAsync([FromQueryObject] SocialClientPageReqVO pageVO) =>
        CommonResult.Success(await socialClientService.GetSocialClientPageAsync(HttpContext.GetTenantScope(), pageVO));
}
