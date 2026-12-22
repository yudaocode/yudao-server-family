using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Security;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.Module.System.Mail;

[ApiController]
[Tags("管理后台 - 邮箱账号")]
[Route("admin-api/system/mail-account")]
public sealed class MailAccountController(IMailService mailService) : ControllerBase
{
    [EndpointSummary("创建邮箱账号")]
    [HttpPost("create")]
    [PreAuthorize("system:mail-account:create")]
    public async Task<CommonResult<long>> CreateMailAccountAsync([FromBody] MailAccountSaveReqVO createReqVO) =>
        CommonResult.Success(await mailService.CreateMailAccountAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("修改邮箱账号")]
    [HttpPut("update")]
    [PreAuthorize("system:mail-account:update")]
    public async Task<CommonResult<bool>> UpdateMailAccountAsync([FromBody] MailAccountSaveReqVO updateReqVO)
    {
        await mailService.UpdateMailAccountAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除邮箱账号")]
    [HttpDelete("delete")]
    [PreAuthorize("system:mail-account:delete")]
    public async Task<CommonResult<bool>> DeleteMailAccountAsync([RequestParam("id")] long id)
    {
        await mailService.DeleteMailAccountAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除邮箱账号")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:mail-account:delete")]
    public async Task<CommonResult<bool>> DeleteMailAccountListAsync([RequestParam("ids")] LongList ids)
    {
        await mailService.DeleteMailAccountListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得邮箱账号")]
    [HttpGet("get")]
    [PreAuthorize("system:mail-account:query")]
    public async Task<CommonResult<MailAccountRespVO?>> GetMailAccountAsync([RequestParam("id")] long id) =>
        CommonResult.Success<MailAccountRespVO?>(await mailService.GetMailAccountAsync(id));

    [EndpointSummary("获得邮箱账号分页")]
    [HttpGet("page")]
    [PreAuthorize("system:mail-account:query")]
    public async Task<CommonResult<PageResult<MailAccountRespVO>>> GetMailAccountPageAsync([FromQueryObject] MailAccountPageReqVO pageReqVO) =>
        CommonResult.Success(await mailService.GetMailAccountPageAsync(pageReqVO));

    [EndpointSummary("获得邮箱账号精简列表")]
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<List<MailAccountSimpleRespVO>>> GetSimpleMailAccountListAsync() =>
        CommonResult.Success(await mailService.GetSimpleMailAccountListAsync());
}

[ApiController]
[Tags("管理后台 - 邮件模版")]
[Route("admin-api/system/mail-template")]
public sealed class MailTemplateController(IMailService mailService) : ControllerBase
{
    [EndpointSummary("创建邮件模版")]
    [HttpPost("create")]
    [PreAuthorize("system:mail-template:create")]
    public async Task<CommonResult<long>> CreateMailTemplateAsync([FromBody] MailTemplateSaveReqVO createReqVO) =>
        CommonResult.Success(await mailService.CreateMailTemplateAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("修改邮件模版")]
    [HttpPut("update")]
    [PreAuthorize("system:mail-template:update")]
    public async Task<CommonResult<bool>> UpdateMailTemplateAsync([FromBody] MailTemplateSaveReqVO updateReqVO)
    {
        await mailService.UpdateMailTemplateAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除邮件模版")]
    [HttpDelete("delete")]
    [PreAuthorize("system:mail-template:delete")]
    public async Task<CommonResult<bool>> DeleteMailTemplateAsync([RequestParam("id")] long id)
    {
        await mailService.DeleteMailTemplateAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除邮件模版")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:mail-template:delete")]
    public async Task<CommonResult<bool>> DeleteMailTemplateListAsync([RequestParam("ids")] LongList ids)
    {
        await mailService.DeleteMailTemplateListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得邮件模版")]
    [HttpGet("get")]
    [PreAuthorize("system:mail-template:query")]
    public async Task<CommonResult<MailTemplateRespVO?>> GetMailTemplateAsync([RequestParam("id")] long id) =>
        CommonResult.Success<MailTemplateRespVO?>(await mailService.GetMailTemplateAsync(id));

    [EndpointSummary("获得邮件模版分页")]
    [HttpGet("page")]
    [PreAuthorize("system:mail-template:query")]
    public async Task<CommonResult<PageResult<MailTemplateRespVO>>> GetMailTemplatePageAsync([FromQueryObject] MailTemplatePageReqVO pageReqVO) =>
        CommonResult.Success(await mailService.GetMailTemplatePageAsync(pageReqVO));

    [EndpointSummary("获得邮件模版精简列表")]
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<List<MailTemplateSimpleRespVO>>> GetSimpleMailTemplateListAsync() =>
        CommonResult.Success(await mailService.GetSimpleMailTemplateListAsync());

    [EndpointSummary("发送短信")]
    [HttpPost("send-mail")]
    [PreAuthorize("system:mail-template:send-mail")]
    public async Task<CommonResult<long>> SendMailAsync([FromBody] MailTemplateSendReqVO sendReqVO) =>
        CommonResult.Success(await mailService.SendMailAsync(HttpContext.GetLoginUserId(), HttpContext.GetTenantScope(), sendReqVO));
}

[ApiController]
[Tags("管理后台 - 邮件日志")]
[Route("admin-api/system/mail-log")]
public sealed class MailLogController(IMailService mailService) : ControllerBase
{
    [EndpointSummary("获得邮箱日志分页")]
    [HttpGet("page")]
    [PreAuthorize("system:mail-log:query")]
    public async Task<CommonResult<PageResult<MailLogRespVO>>> GetMailLogPageAsync([FromQueryObject] MailLogPageReqVO pageVO) =>
        CommonResult.Success(await mailService.GetMailLogPageAsync(pageVO));

    [EndpointSummary("获得邮箱日志")]
    [HttpGet("get")]
    [PreAuthorize("system:mail-log:query")]
    public async Task<CommonResult<MailLogRespVO?>> GetMailLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<MailLogRespVO?>(await mailService.GetMailLogAsync(id));
}
