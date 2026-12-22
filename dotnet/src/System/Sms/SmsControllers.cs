using System.Text;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Excel;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Sms;

[ApiController]
[Tags("管理后台 - 短信渠道")]
[Route("admin-api/system/sms-channel")]
public sealed class SmsChannelController(ISmsService smsService) : ControllerBase
{
    [EndpointSummary("创建短信渠道")]
    [HttpPost("create")]
    [PreAuthorize("system:sms-channel:create")]
    public async Task<CommonResult<long>> CreateSmsChannelAsync([FromBody] SmsChannelSaveReqVO createReqVO) =>
        CommonResult.Success(await smsService.CreateSmsChannelAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("更新短信渠道")]
    [HttpPut("update")]
    [PreAuthorize("system:sms-channel:update")]
    public async Task<CommonResult<bool>> UpdateSmsChannelAsync([FromBody] SmsChannelSaveReqVO updateReqVO)
    {
        await smsService.UpdateSmsChannelAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除短信渠道")]
    [HttpDelete("delete")]
    [PreAuthorize("system:sms-channel:delete")]
    public async Task<CommonResult<bool>> DeleteSmsChannelAsync([RequestParam("id")] long id)
    {
        await smsService.DeleteSmsChannelAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除短信渠道")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:sms-channel:delete")]
    public async Task<CommonResult<bool>> DeleteSmsChannelListAsync([RequestParam("ids")] LongList ids)
    {
        await smsService.DeleteSmsChannelListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得短信渠道")]
    [HttpGet("get")]
    [PreAuthorize("system:sms-channel:query")]
    public async Task<CommonResult<SmsChannelRespVO?>> GetSmsChannelAsync([RequestParam("id")] long id) =>
        CommonResult.Success<SmsChannelRespVO?>(await smsService.GetSmsChannelAsync(id));

    [EndpointSummary("获得短信渠道分页")]
    [HttpGet("page")]
    [PreAuthorize("system:sms-channel:query")]
    public async Task<CommonResult<PageResult<SmsChannelRespVO>>> GetSmsChannelPageAsync([FromQueryObject] SmsChannelPageReqVO pageVO) =>
        CommonResult.Success(await smsService.GetSmsChannelPageAsync(pageVO));

    [EndpointSummary("获得短信渠道精简列表")]
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<List<SmsChannelSimpleRespVO>>> GetSimpleSmsChannelListAsync() =>
        CommonResult.Success(await smsService.GetSimpleSmsChannelListAsync());
}

[ApiController]
[Tags("管理后台 - 短信模板")]
[Route("admin-api/system/sms-template")]
public sealed class SmsTemplateController(ISmsService smsService, ExcelExporter excel) : ControllerBase
{
    [EndpointSummary("创建短信模板")]
    [HttpPost("create")]
    [PreAuthorize("system:sms-template:create")]
    public async Task<CommonResult<long>> CreateSmsTemplateAsync([FromBody] SmsTemplateSaveReqVO createReqVO) =>
        CommonResult.Success(await smsService.CreateSmsTemplateAsync(HttpContext.GetLoginUserId(), createReqVO));

    [EndpointSummary("更新短信模板")]
    [HttpPut("update")]
    [PreAuthorize("system:sms-template:update")]
    public async Task<CommonResult<bool>> UpdateSmsTemplateAsync([FromBody] SmsTemplateSaveReqVO updateReqVO)
    {
        await smsService.UpdateSmsTemplateAsync(HttpContext.GetLoginUserId(), updateReqVO);
        return CommonResult.Success(true);
    }

    [EndpointSummary("删除短信模板")]
    [HttpDelete("delete")]
    [PreAuthorize("system:sms-template:delete")]
    public async Task<CommonResult<bool>> DeleteSmsTemplateAsync([RequestParam("id")] long id)
    {
        await smsService.DeleteSmsTemplateAsync(HttpContext.GetLoginUserId(), id);
        return CommonResult.Success(true);
    }

    [EndpointSummary("批量删除短信模板")]
    [HttpDelete("delete-list")]
    [PreAuthorize("system:sms-template:delete")]
    public async Task<CommonResult<bool>> DeleteSmsTemplateListAsync([RequestParam("ids")] LongList ids)
    {
        await smsService.DeleteSmsTemplateListAsync(HttpContext.GetLoginUserId(), ids);
        return CommonResult.Success(true);
    }

    [EndpointSummary("获得短信模板")]
    [HttpGet("get")]
    [PreAuthorize("system:sms-template:query")]
    public async Task<CommonResult<SmsTemplateRespVO?>> GetSmsTemplateAsync([RequestParam("id")] long id) =>
        CommonResult.Success<SmsTemplateRespVO?>(await smsService.GetSmsTemplateAsync(id));

    [EndpointSummary("获得短信模板分页")]
    [HttpGet("page")]
    [PreAuthorize("system:sms-template:query")]
    public async Task<CommonResult<PageResult<SmsTemplateRespVO>>> GetSmsTemplatePageAsync([FromQueryObject] SmsTemplatePageReqVO pageVO) =>
        CommonResult.Success(await smsService.GetSmsTemplatePageAsync(pageVO));

    [EndpointSummary("获得短信模板精简列表")]
    [HttpGet("list-all-simple")]
    [HttpGet("simple-list")]
    public async Task<CommonResult<List<SmsTemplateSimpleRespVO>>> GetSimpleSmsTemplateListAsync() =>
        CommonResult.Success(await smsService.GetSimpleSmsTemplateListAsync());

    [EndpointSummary("导出短信模板 Excel")]
    [HttpGet("export-excel")]
    [PreAuthorize("system:sms-template:export")]
    public async Task<IActionResult> ExportSmsTemplateExcelAsync([FromQueryObject] SmsTemplatePageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await smsService.GetSmsTemplatePageAsync(exportReqVO)).List;
        return excel.Download(SmsTemplateExcel.FileName, SmsTemplateExcel.SheetName, SmsTemplateExcel.Columns, list);
    }

    [EndpointSummary("发送短信")]
    [HttpPost("send-sms")]
    [PreAuthorize("system:sms-template:send-sms")]
    public async Task<CommonResult<long>> SendSmsAsync([FromBody] SmsTemplateSendReqVO sendReqVO) =>
        CommonResult.Success(await smsService.SendSmsAsync(HttpContext.GetLoginUserId(), sendReqVO));
}

[ApiController]
[Tags("管理后台 - 短信日志")]
[Route("admin-api/system/sms-log")]
public sealed class SmsLogController(ISmsService smsService, ExcelExporter excel) : ControllerBase
{
    [EndpointSummary("导出短信日志 Excel")]
    [HttpGet("export-excel")]
    [PreAuthorize("system:sms-log:export")]
    public async Task<IActionResult> ExportSmsLogExcelAsync([FromQueryObject] SmsLogPageReqVO exportReqVO)
    {
        exportReqVO.PageSize = PageParam.PageSizeNone;
        var list = (await smsService.GetSmsLogPageAsync(exportReqVO)).List;
        return excel.Download(SmsLogExcel.FileName, SmsLogExcel.SheetName, SmsLogExcel.Columns, list);
    }

    [EndpointSummary("获得短信日志分页")]
    [HttpGet("page")]
    [PreAuthorize("system:sms-log:query")]
    public async Task<CommonResult<PageResult<SmsLogRespVO>>> GetSmsLogPageAsync([FromQueryObject] SmsLogPageReqVO pageReqVO) =>
        CommonResult.Success(await smsService.GetSmsLogPageAsync(pageReqVO));

    [EndpointSummary("获得短信日志")]
    [HttpGet("get")]
    [PreAuthorize("system:sms-log:query")]
    public async Task<CommonResult<SmsLogRespVO?>> GetSmsLogAsync([RequestParam("id")] long id) =>
        CommonResult.Success<SmsLogRespVO?>(await smsService.GetSmsLogAsync(id));
}

[ApiController]
[Tags("管理后台 - 短信回调")]
[Route("admin-api/system/sms/callback")]
public sealed class SmsCallbackController(ISmsService smsService) : ControllerBase
{
    /// <summary>回调请求体的上限。</summary>
    private const int BodyLimit = 2 << 20;

    [EndpointSummary("阿里云短信的回调")]
    [HttpPost("aliyun")]
    [PermitAll]
    [TenantIgnore]
    public Task<CommonResult<bool>> ReceiveAliyunSmsStatusAsync() => ReceiveAsync(SmsChannel.Aliyun, requiredBody: false);

    [EndpointSummary("腾讯云短信的回调")]
    [HttpPost("tencent")]
    [PermitAll]
    [TenantIgnore]
    public Task<CommonResult<bool>> ReceiveTencentSmsStatusAsync() => ReceiveAsync(SmsChannel.Tencent, requiredBody: false);

    [EndpointSummary("华为云短信的回调")]
    [HttpPost("huawei")]
    [PermitAll]
    [TenantIgnore]
    public Task<CommonResult<bool>> ReceiveHuaweiSmsStatusAsync() => ReceiveAsync(SmsChannel.Huawei, requiredBody: true);

    [EndpointSummary("七牛云短信的回调")]
    [HttpPost("qiniu")]
    [PermitAll]
    [TenantIgnore]
    public Task<CommonResult<bool>> ReceiveQiniuSmsStatusAsync() => ReceiveAsync(SmsChannel.Qiniu, requiredBody: true);

    /// <summary>
    /// 阿里云、腾讯云用 ServletUtils.getBody（空请求体按空串交给解析，解析失败为系统异常）；华为云、七牛云用 <c>@RequestBody String</c>（空请求体报
    /// 「请求参数类型错误: request body 缺失」）。表单 POST 的请求体已由 API 日志按参数表读走（Java 的 ApiAccessLogFilter 同样先取参数）：
    /// <c>@RequestBody</c> 读到按参数表重新拼成的请求体，getBody 读到空串。
    /// </summary>
    private async Task<CommonResult<bool>> ReceiveAsync(string channelCode, bool requiredBody)
    {
        var text = await ServletParameters.FormPostBodyAsync(HttpContext);
        if (text is not null)
        {
            if (!requiredBody)
            {
                text = "";
            }
            else if (text.Length == 0)
            {
                throw new ServiceException(400, "请求参数类型错误: request body 缺失");
            }
        }
        else
        {
            text = await ReadBodyAsync();
            if (requiredBody && text.Length == 0)
            {
                throw new ServiceException(400, "请求参数类型错误: request body 缺失");
            }
        }
        await smsService.ReceiveSmsStatusAsync(channelCode, text);
        return CommonResult.Success(true);
    }

    private async Task<string> ReadBodyAsync()
    {
        var body = Request.Body;
        if (body.CanSeek)
        {
            body.Position = 0;
        }
        using var buffer = new MemoryStream();
        var chunk = new byte[16 * 1024];
        while (true)
        {
            var read = await body.ReadAsync(chunk, HttpContext.RequestAborted);
            if (read == 0)
            {
                break;
            }
            if (buffer.Length + read > BodyLimit)
            {
                throw new ServiceException(400, "请求体过大，请调整后重试");
            }
            await buffer.WriteAsync(chunk.AsMemory(0, read), HttpContext.RequestAborted);
        }
        return Encoding.UTF8.GetString(buffer.GetBuffer(), 0, (int)buffer.Length);
    }
}
