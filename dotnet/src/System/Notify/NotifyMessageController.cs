using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Notify;

[ApiController]
[Tags("管理后台 - 我的站内信")]
[Route("admin-api/system/notify-message")]
public sealed class NotifyMessageController(INotifyMessageService notifyMessageService) : ControllerBase
{
    [EndpointSummary("获得站内信")]
    [HttpGet("get")]
    [PreAuthorize("system:notify-message:query")]
    public async Task<CommonResult<NotifyMessageRespVO?>> GetNotifyMessageAsync([RequestParam("id")] long id) =>
        CommonResult.Success<NotifyMessageRespVO?>(await notifyMessageService.GetNotifyMessageAsync(HttpContext.GetTenantScope(), id));

    [EndpointSummary("获得站内信分页")]
    [HttpGet("page")]
    [PreAuthorize("system:notify-message:query")]
    public async Task<CommonResult<PageResult<NotifyMessageRespVO>>> GetNotifyMessagePageAsync(
        [FromQueryObject] NotifyMessagePageReqVO pageVO) =>
        CommonResult.Success(await notifyMessageService.GetNotifyMessagePageAsync(HttpContext.GetTenantScope(), pageVO));

    [EndpointSummary("获得我的站内信分页")]
    [HttpGet("my-page")]
    public async Task<CommonResult<PageResult<NotifyMessageRespVO>>> GetMyNotifyMessagePageAsync(
        [FromQueryObject] NotifyMessageMyPageReqVO pageVO) =>
        CommonResult.Success(await notifyMessageService.GetMyNotifyMessagePageAsync(HttpContext.GetTenantScope(), pageVO,
            LoginUserId(), UserType.Admin));

    [EndpointSummary("标记站内信为已读")]
    [HttpPut("update-read")]
    public async Task<CommonResult<bool>> UpdateNotifyMessageReadAsync([RequestParam("ids")] LongList ids)
    {
        await notifyMessageService.UpdateNotifyMessageReadAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids,
            LoginUserId(), UserType.Admin);
        return CommonResult.Success(true);
    }

    [EndpointSummary("标记所有站内信为已读")]
    [HttpPut("update-all-read")]
    public async Task<CommonResult<bool>> UpdateAllNotifyMessageReadAsync()
    {
        await notifyMessageService.UpdateAllNotifyMessageReadAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(),
            LoginUserId(), UserType.Admin);
        return CommonResult.Success(true);
    }

    /// <summary><c>@RequestParam(name = "size", defaultValue = "10") Integer size</c>。</summary>
    [EndpointSummary("获取当前用户的最新站内信列表，默认 10 条")]
    [HttpGet("get-unread-list")]
    public async Task<CommonResult<List<NotifyMessageRespVO>>> GetUnreadNotifyMessageListAsync(
        [RequestParam("size", Required = false, DefaultValue = "10")] int size) =>
        CommonResult.Success(await notifyMessageService.GetUnreadNotifyMessageListAsync(HttpContext.GetTenantScope(), LoginUserId(),
            UserType.Admin, size));

    [EndpointSummary("获得当前用户的未读站内信数量")]
    [HttpGet("get-unread-count")]
    public async Task<CommonResult<long>> GetUnreadNotifyMessageCountAsync() =>
        CommonResult.Success(await notifyMessageService.GetUnreadNotifyMessageCountAsync(HttpContext.GetTenantScope(), LoginUserId(),
            UserType.Admin));

    /// <summary>这些接口要求登录，登录用户一定存在。</summary>
    private long LoginUserId() => HttpContext.GetLoginUserId() ?? 0;
}
