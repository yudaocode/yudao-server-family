using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Notify;

[ApiController]
[Route("admin-api/system/notify-template")]
public sealed class NotifyTemplateController(INotifyTemplateService notifyTemplateService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("system:notify-template:create")]
    public async Task<CommonResult<long>> CreateNotifyTemplateAsync([FromBody] NotifyTemplateSaveReqVO createReqVO) =>
        CommonResult.Success(await notifyTemplateService.CreateNotifyTemplateAsync(HttpContext.GetLoginUserId(), createReqVO));

    [HttpPut("update")]
    [PreAuthorize("system:notify-template:update")]
    public async Task<CommonResult<bool>> UpdateNotifyTemplateAsync([FromBody] NotifyTemplateSaveReqVO updateReqVO)
    {
        await notifyTemplateService.UpdateNotifyTemplateAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("system:notify-template:delete")]
    public async Task<CommonResult<bool>> DeleteNotifyTemplateAsync([RequestParam("id")] long id)
    {
        await notifyTemplateService.DeleteNotifyTemplateAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("system:notify-template:delete")]
    public async Task<CommonResult<bool>> DeleteNotifyTemplateListAsync([RequestParam("ids")] LongList ids)
    {
        await notifyTemplateService.DeleteNotifyTemplateListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("get")]
    [PreAuthorize("system:notify-template:query")]
    public async Task<CommonResult<NotifyTemplateRespVO?>> GetNotifyTemplateAsync([RequestParam("id")] long id) =>
        CommonResult.Success<NotifyTemplateRespVO?>(await notifyTemplateService.GetNotifyTemplateAsync(id));

    [HttpGet("page")]
    [PreAuthorize("system:notify-template:query")]
    public async Task<CommonResult<PageResult<NotifyTemplateRespVO>>> GetNotifyTemplatePageAsync(
        [FromQueryObject] NotifyTemplatePageReqVO pageVO) =>
        CommonResult.Success(await notifyTemplateService.GetNotifyTemplatePageAsync(pageVO));

    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<List<NotifyTemplateSimpleRespVO>>> GetSimpleNotifyTemplateListAsync() =>
        CommonResult.Success(await notifyTemplateService.GetEnabledNotifyTemplateListAsync());

    [HttpPost("send-notify")]
    [PreAuthorize("system:notify-template:send-notify")]
    public async Task<CommonResult<long?>> SendNotifyAsync([FromBody] NotifyTemplateSendReqVO sendReqVO) =>
        CommonResult.Success(await notifyTemplateService.SendNotifyAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), sendReqVO));
}
