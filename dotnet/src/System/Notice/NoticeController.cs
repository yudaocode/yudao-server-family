using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Notice;

[ApiController]
[Route("admin-api/system/notice")]
public sealed class NoticeController(INoticeService noticeService) : ControllerBase
{
    [HttpPost("create")]
    [PreAuthorize("system:notice:create")]
    public async Task<CommonResult<long>> CreateNoticeAsync([FromBody] NoticeSaveReqVO createReqVO)
    {
        var id = await noticeService.CreateNoticeAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), createReqVO);
        return CommonResult.Success(id);
    }

    [HttpPut("update")]
    [PreAuthorize("system:notice:update")]
    public async Task<CommonResult<bool>> UpdateNoticeAsync([FromBody] NoticeSaveReqVO updateReqVO)
    {
        await noticeService.UpdateNoticeAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete")]
    [PreAuthorize("system:notice:delete")]
    public async Task<CommonResult<bool>> DeleteNoticeAsync([RequestParam("id")] long id)
    {
        await noticeService.DeleteNoticeAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [HttpDelete("delete-list")]
    [PreAuthorize("system:notice:delete")]
    public async Task<CommonResult<bool>> DeleteNoticeListAsync([RequestParam("ids")] LongList ids)
    {
        await noticeService.DeleteNoticeListAsync(HttpContext.GetTenantScope(), HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [HttpGet("page")]
    [PreAuthorize("system:notice:query")]
    public async Task<CommonResult<PageResult<NoticeRespVO>>> GetNoticePageAsync([FromQueryObject] NoticePageReqVO pageReqVO) =>
        CommonResult.Success(await noticeService.GetNoticePageAsync(HttpContext.GetTenantScope(), pageReqVO));

    [HttpGet("get")]
    [PreAuthorize("system:notice:query")]
    public async Task<CommonResult<NoticeRespVO?>> GetNoticeAsync([RequestParam("id")] long id) =>
        CommonResult.Success<NoticeRespVO?>(await noticeService.GetNoticeAsync(HttpContext.GetTenantScope(), id));

    /// <summary>transport 缺省或为空串时取 WEBSOCKET（@RequestParam defaultValue）。</summary>
    [HttpPost("push")]
    [PreAuthorize("system:notice:update")]
    public async Task<CommonResult<bool>> PushAsync([RequestParam("id")] long id,
        [RequestParam("transport", Required = false, DefaultValue = NoticeService.TransportWebSocket)] string transport)
    {
        await noticeService.PushNoticeAsync(HttpContext.GetTenantScope(), id, transport);
        return CommonResult.Success(true);
    }
}
