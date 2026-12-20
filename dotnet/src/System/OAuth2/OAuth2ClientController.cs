using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.OAuth2;

[ApiController]
[Route("admin-api/system/oauth2-client")]
public sealed class OAuth2ClientController(IOAuth2ClientService oauth2ClientService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("system:oauth2-client:create")]
    public async Task<CommonResult<long>> CreateOAuth2ClientAsync([FromBody] OAuth2ClientSaveReqVO createReqVO) =>
        CommonResult.Success(await oauth2ClientService.CreateOAuth2ClientAsync(HttpContext.GetLoginUserId(), createReqVO));

    [HttpPut("update")]
    [PreAuthorize("system:oauth2-client:update")]
    public async Task<CommonResult<bool>> UpdateOAuth2ClientAsync([FromBody] OAuth2ClientSaveReqVO updateReqVO)
    {
        await oauth2ClientService.UpdateOAuth2ClientAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("system:oauth2-client:delete")]
    public async Task<CommonResult<bool>> DeleteOAuth2ClientAsync([RequestParam("id")] long id)
    {
        await oauth2ClientService.DeleteOAuth2ClientAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("system:oauth2-client:delete")]
    public async Task<CommonResult<bool>> DeleteOAuth2ClientListAsync([RequestParam("ids")] LongList ids)
    {
        await oauth2ClientService.DeleteOAuth2ClientListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("get")]
    [PreAuthorize("system:oauth2-client:query")]
    public async Task<CommonResult<OAuth2ClientRespVO?>> GetOAuth2ClientAsync([RequestParam("id")] long id) =>
        CommonResult.Success<OAuth2ClientRespVO?>(await oauth2ClientService.GetOAuth2ClientAsync(id));

    [HttpGet("page")]
    [PreAuthorize("system:oauth2-client:query")]
    public async Task<CommonResult<PageResult<OAuth2ClientRespVO>>> GetOAuth2ClientPageAsync([FromQueryObject] OAuth2ClientPageReqVO pageVO) =>
        CommonResult.Success(await oauth2ClientService.GetOAuth2ClientPageAsync(pageVO));
}
