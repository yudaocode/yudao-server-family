using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Notify;

[ApiController]
[Route("admin-api/system/notify-message")]
public sealed class NotifyMessageController(INotifyMessageService notifyMessageService) : ControllerBase
{
    [HttpGet("get")]
    [PreAuthorize("system:notify-message:query")]
    public async Task<CommonResult<NotifyMessageRespVO?>> GetNotifyMessageAsync([RequestParam("id")] long id) =>
        CommonResult.Success<NotifyMessageRespVO?>(await notifyMessageService.GetNotifyMessageAsync(HttpContext.GetTenantScope(), id));

    [HttpGet("page")]
    [PreAuthorize("system:notify-message:query")]
    public async Task<CommonResult<PageResult<NotifyMessageRespVO>>> GetNotifyMessagePageAsync(
        [FromQueryObject] NotifyMessagePageReqVO pageVO) =>
        CommonResult.Success(await notifyMessageService.GetNotifyMessagePageAsync(HttpContext.GetTenantScope(), pageVO));

    [HttpGet("my-page")]
    public async Task<CommonResult<PageResult<NotifyMessageRespVO>>> GetMyNotifyMessagePageAsync(
        [FromQueryObject] NotifyMessageMyPageReqVO pageVO) =>
        CommonResult.Success(await notifyMessageService.GetMyNotifyMessagePageAsync(HttpContext.GetTenantScope(), pageVO,
            LoginUserId(), SecurityConstants.UserTypeAdmin));

    [HttpPut("update-read")]
    public async Task<CommonResult<bool>> UpdateNotifyMessageReadAsync([RequestParam("ids")] LongList ids)
    {
        await notifyMessageService.UpdateNotifyMessageReadAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids,
            LoginUserId(), SecurityConstants.UserTypeAdmin);
        return CommonResult.Success(true);
    }

    [HttpPut("update-all-read")]
    public async Task<CommonResult<bool>> UpdateAllNotifyMessageReadAsync()
    {
        await notifyMessageService.UpdateAllNotifyMessageReadAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(),
            LoginUserId(), SecurityConstants.UserTypeAdmin);
        return CommonResult.Success(true);
    }

    /// <summary><c>@RequestParam(name = "size", defaultValue = "10") Integer size</c>。</summary>
    [HttpGet("get-unread-list")]
    public async Task<CommonResult<List<NotifyMessageRespVO>>> GetUnreadNotifyMessageListAsync(
        [RequestParam("size", Required = false, DefaultValue = "10")] int size) =>
        CommonResult.Success(await notifyMessageService.GetUnreadNotifyMessageListAsync(HttpContext.GetTenantScope(), LoginUserId(),
            SecurityConstants.UserTypeAdmin, size));

    [HttpGet("get-unread-count")]
    public async Task<CommonResult<long>> GetUnreadNotifyMessageCountAsync() =>
        CommonResult.Success(await notifyMessageService.GetUnreadNotifyMessageCountAsync(HttpContext.GetTenantScope(), LoginUserId(),
            SecurityConstants.UserTypeAdmin));

    /// <summary>这些接口要求登录，登录用户一定存在。</summary>
    private long LoginUserId() => HttpContext.GetLoginUserId() ?? 0;
}
