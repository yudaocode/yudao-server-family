using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Notice;

[ApiController]
[Tags("管理后台 - 通知公告")]
[Route("admin-api/system/notice")]
public sealed class NoticeController(INoticeService noticeService) : ControllerBase
{
    [EndpointSummary("创建通知公告")]
    [HttpPost("create")]
    [PreAuthorize("system:notice:create")]
    public async Task<CommonResult<long>> CreateNoticeAsync([FromBody] NoticeSaveReqVO createReqVO)
    {
        var id = await noticeService.CreateNoticeAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [EndpointSummary("修改通知公告")]
    [HttpPut("update")]
    [PreAuthorize("system:notice:update")]
    public async Task<CommonResult<bool>> UpdateNoticeAsync([FromBody] NoticeSaveReqVO updateReqVO)
    {
        await noticeService.UpdateNoticeAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除通知公告")]
    [HttpDelete("delete")]
    [PreAuthorize("system:notice:delete")]
    public async Task<CommonResult<bool>> DeleteNoticeAsync([RequestParam("id")] long id)
    {
        await noticeService.DeleteNoticeAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除通知公告")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:notice:delete")]
    public async Task<CommonResult<bool>> DeleteNoticeListAsync([RequestParam("ids")] LongList ids)
    {
        await noticeService.DeleteNoticeListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获取通知公告列表")]
    [HttpGet("page")]
    [PreAuthorize("system:notice:query")]
    public async Task<CommonResult<PageResult<NoticeRespVO>>> GetNoticePageAsync([FromQueryObject] NoticePageReqVO pageReqVO) =>
        CommonResult.Success(await noticeService.GetNoticePageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [EndpointSummary("获得通知公告")]
    [HttpGet("get")]
    [PreAuthorize("system:notice:query")]
    public async Task<CommonResult<NoticeRespVO?>> GetNoticeAsync([RequestParam("id")] long id) =>
        CommonResult.Success<NoticeRespVO?>(await noticeService.GetNoticeAsync(HttpContext.GetTenantScope(), id));

    /// <summary>transport 缺省或为空串时取 WEBSOCKET（@RequestParam defaultValue）。</summary>
    [EndpointSummary("推送通知公告")]
    [HttpPost("push")]
    [PreAuthorize("system:notice:update")]
    public async Task<CommonResult<bool>> PushAsync([RequestParam("id")] long id,
        [RequestParam("transport", Required = false, DefaultValue = NoticeService.TransportWebSocket)] string transport)
    {
        await noticeService.PushNoticeAsync(HttpContext.GetTenantScope(), id, transport);
        return CommonResult.Success(true);
    }
}
