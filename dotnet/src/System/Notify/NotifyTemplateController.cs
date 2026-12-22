using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Notify;

[ApiController]
[Tags("管理后台 - 站内信模版")]
[Route("admin-api/system/notify-template")]
public sealed class NotifyTemplateController(INotifyTemplateService notifyTemplateService) : ControllerBase
{
    [EndpointSummary("创建站内信模版")]
    [HttpPost("create")]
    [PreAuthorize("system:notify-template:create")]
    public async Task<CommonResult<long>> CreateNotifyTemplateAsync([FromBody] NotifyTemplateSaveReqVO createReqVO) =>
        CommonResult.Success(await notifyTemplateService.CreateNotifyTemplateAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("更新站内信模版")]
    [HttpPut("update")]
    [PreAuthorize("system:notify-template:update")]
    public async Task<CommonResult<bool>> UpdateNotifyTemplateAsync([FromBody] NotifyTemplateSaveReqVO updateReqVO)
    {
        await notifyTemplateService.UpdateNotifyTemplateAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除站内信模版")]
    [HttpDelete("delete")]
    [PreAuthorize("system:notify-template:delete")]
    public async Task<CommonResult<bool>> DeleteNotifyTemplateAsync([RequestParam("id")] long id)
    {
        await notifyTemplateService.DeleteNotifyTemplateAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除站内信模版")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:notify-template:delete")]
    public async Task<CommonResult<bool>> DeleteNotifyTemplateListAsync([RequestParam("ids")] LongList ids)
    {
        await notifyTemplateService.DeleteNotifyTemplateListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得站内信模版")]
    [HttpGet("get")]
    [PreAuthorize("system:notify-template:query")]
    public async Task<CommonResult<NotifyTemplateRespVO?>> GetNotifyTemplateAsync([RequestParam("id")] long id) =>
        CommonResult.Success<NotifyTemplateRespVO?>(await notifyTemplateService.GetNotifyTemplateAsync(id));

    [EndpointSummary("获得站内信模版分页")]
    [HttpGet("page")]
    [PreAuthorize("system:notify-template:query")]
    public async Task<CommonResult<PageResult<NotifyTemplateRespVO>>> GetNotifyTemplatePageAsync(
        [FromQueryObject] NotifyTemplatePageReqVO pageVO) =>
        CommonResult.Success(await notifyTemplateService.GetNotifyTemplatePageAsync(pageVO));

    [EndpointSummary("获得站内信模版精简列表")]
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<List<NotifyTemplateSimpleRespVO>>> GetSimpleNotifyTemplateListAsync() =>
        CommonResult.Success(await notifyTemplateService.GetEnabledNotifyTemplateListAsync());

    [EndpointSummary("发送站内信")]
    [HttpPost("send-notify")]
    [PreAuthorize("system:notify-template:send-notify")]
    public async Task<CommonResult<long?>> SendNotifyAsync([FromBody] NotifyTemplateSendReqVO sendReqVO) =>
        CommonResult.Success(await notifyTemplateService.SendNotifyAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), sendReqVO));
}
