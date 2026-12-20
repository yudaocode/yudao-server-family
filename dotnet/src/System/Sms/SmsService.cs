using Microsoft.Extensions.Logging;
using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;
using Yudao.Module.System.Notify;

namespace Yudao.Module.System.Sms;

/// <summary>
/// 短信渠道、模板、日志、发送与回调，对应 Java SmsChannelServiceImpl、SmsTemplateServiceImpl、SmsLogServiceImpl、SmsSendServiceImpl。
/// 四张表都标注 @TenantIgnore。Java 的 SmsClientFactory 按渠道编号缓存客户端，模板按编码缓存在 Redis（sms_template，修改、删除时清空）；
/// 这里每次查库并新建客户端，经接口的结果相同（dotnet/AGENTS.md 第 13 节）。
/// </summary>
public interface ISmsService
{
    Task<long> CreateSmsChannelAsync(long? operatorId, SmsChannelSaveReqVO request);

    /// <summary>SmsChannelServiceImpl#updateSmsChannel：id 为 null 时查不到，报渠道不存在；remark、apiSecret、callbackUrl 为 null 时不写。</summary>
    Task UpdateSmsChannelAsync(long? operatorId, SmsChannelSaveReqVO request);

    /// <summary>SmsChannelServiceImpl#deleteSmsChannel：先校验存在，再校验没有模板使用该渠道。</summary>
    Task DeleteSmsChannelAsync(long? operatorId, long id);

    /// <summary>SmsChannelServiceImpl#deleteSmsChannelList：不校验存在，逐个校验没有模板使用，再批量删除。</summary>
    Task DeleteSmsChannelListAsync(long? operatorId, LongList ids);

    Task<SmsChannelRespVO?> GetSmsChannelAsync(long id);

    Task<PageResult<SmsChannelRespVO>> GetSmsChannelPageAsync(SmsChannelPageReqVO request);

    /// <summary>全部渠道（含关闭的），按编号排序。</summary>
    Task<List<SmsChannelSimpleRespVO>> GetSimpleSmsChannelListAsync();

    /// <summary>SmsTemplateServiceImpl#createSmsTemplate：校验渠道 → 编码唯一 → 渠道侧模板；参数名从内容解析，渠道编码取自渠道。</summary>
    Task<long> CreateSmsTemplateAsync(long? operatorId, SmsTemplateSaveReqVO request);

    /// <summary>SmsTemplateServiceImpl#updateSmsTemplate：校验存在 → 渠道 → 编码唯一 → 渠道侧模板；remark 为 null 时不写。</summary>
    Task UpdateSmsTemplateAsync(long? operatorId, SmsTemplateSaveReqVO request);

    Task DeleteSmsTemplateAsync(long? operatorId, long id);

    /// <summary>SmsTemplateServiceImpl#deleteSmsTemplateList：不校验存在，空集合不删。</summary>
    Task DeleteSmsTemplateListAsync(long? operatorId, LongList ids);

    Task<SmsTemplateRespVO?> GetSmsTemplateAsync(long id);

    Task<PageResult<SmsTemplateRespVO>> GetSmsTemplatePageAsync(SmsTemplatePageReqVO request);

    /// <summary>开启的模板，按主键顺序。</summary>
    Task<List<SmsTemplateSimpleRespVO>> GetSimpleSmsTemplateListAsync();

    /// <summary>SmsTemplateController#sendSms → SmsSendServiceImpl#sendSingleSmsToAdmin：按管理员发送，userId 为 null。</summary>
    Task<long> SendSmsAsync(long? operatorId, SmsTemplateSendReqVO request);

    Task<SmsLogRespVO?> GetSmsLogAsync(long id);

    Task<PageResult<SmsLogRespVO>> GetSmsLogPageAsync(SmsLogPageReqVO request);

    /// <summary>
    /// SmsSendServiceImpl#receiveSmsStatus：按渠道编码的客户端解析回调，逐条更新接收结果，遇到错误即停止。只更新该渠道发出的日志（Java 只按
    /// 日志编号或流水号，一个渠道的回调可以改写其它渠道的日志）。
    /// </summary>
    Task ReceiveSmsStatusAsync(string channelCode, string text);
}

/// <summary>短信的发送状态（SmsSendStatusEnum）与接收状态（SmsReceiveStatusEnum）。</summary>
internal static class SmsStatus
{
    public const int SendInit = 0;
    public const int SendSuccess = 10;
    public const int SendFailure = 20;
    public const int SendIgnore = 30;

    public const int ReceiveInit = 0;
    public const int ReceiveSuccess = 10;
    public const int ReceiveFailure = 20;
}

/// <summary>短信模板参数与认证验证码的遮蔽。</summary>
internal static class SmsTemplateParams
{
    /// <summary>短信日志里遮蔽后的验证码（日志的正文与参数只存它，渠道收到原值）。</summary>
    public const string MaskedValue = "******";

    /// <summary>认证验证码模板的参数名（SmsCodeServiceImpl#sendSmsCode 的 "code"）。</summary>
    public const string CodeParam = "code";

    public static List<string?>? Decode(string? text) => JacksonStringList.Decode(text, "短信模板的 params");

    /// <summary>是否为认证验证码场景的模板编码（SmsSceneEnum）。</summary>
    public static bool IsCodeTemplate(string templateCode) => SystemEnums.SmsSceneTemplateCodes.Values.Contains(templateCode);

    /// <summary>
    /// 认证验证码模板的日志：参数里的 code 换成 <see cref="MaskedValue"/>，正文里出现的该值同样替换（宁可多遮）。其它模板原样返回。
    /// </summary>
    public static (JsonValue? Params, string Content) MaskStoredCode(string templateCode, JsonValue? parameters, string content)
    {
        if (!IsCodeTemplate(templateCode) || parameters is null)
        {
            return (parameters, content);
        }
        var value = parameters.Get(CodeParam);
        if (value.IsNull)
        {
            return (parameters, content);
        }
        var text = value.ToJavaString();
        if (text.Length > 0 && text != MaskedValue)
        {
            content = content.Replace(text, MaskedValue, StringComparison.Ordinal);
        }
        return (parameters.With(CodeParam, JsonValue.OfString(MaskedValue)), content);
    }

    /// <summary>
    /// SmsSendServiceImpl#buildTemplateParams：按模板的参数名顺序（可重复）取值，值为 null 时报缺失。templateParams 为 null 而模板有参数时
    /// Java 空指针，按系统异常。
    /// </summary>
    public static List<SmsParam> Build(SmsTemplateDO template, JsonValue? templateParams)
    {
        var keys = Decode(template.Params) ?? throw new InvalidOperationException($"短信模板 {template.Id} 的 params 为 null");
        var result = new List<SmsParam>(keys.Count);
        foreach (var key in keys)
        {
            if (templateParams is null || templateParams.IsNull)
            {
                throw new InvalidOperationException($"短信模板 {template.Code} 有参数，templateParams 为 null");
            }
            if (key is null)
            {
                throw ServiceException.Of(ErrorCodeConstants.SmsSendMobileTemplateParamMiss, "null");
            }
            var value = templateParams.Get(key);
            if (value.IsNull)
            {
                throw ServiceException.Of(ErrorCodeConstants.SmsSendMobileTemplateParamMiss, key);
            }
            result.Add(new SmsParam(key, value));
        }
        return result;
    }
}

/// <summary><see cref="ISmsService"/> 的实现，另含验证码用到的发送入口。没有事务，与 Java 相同。</summary>
internal sealed partial class SmsService(
    DbFactory dbFactory,
    SmsRepository repository,
    SmsSendQueue sendQueue,
    SmsClientOptions clientOptions,
    AppClock clock,
    ILogger<SmsService> logger) : ISmsService
{
    /// <summary>后台发送一条短信（含渠道请求与回写日志）的上限。</summary>
    private static readonly TimeSpan SendTimeout = TimeSpan.FromMinutes(2);

    // ---------- 短信渠道 ----------

    public Task<long> CreateSmsChannelAsync(long? operatorId, SmsChannelSaveReqVO request)
    {
        var row = new SmsChannelDO
        {
            Id = request.Id ?? 0,
            Signature = request.Signature!,
            Code = request.Code!,
            Status = request.Status!.Value,
            Remark = request.Remark,
            ApiKey = request.ApiKey!,
            ApiSecret = request.ApiSecret,
            CallbackUrl = request.CallbackUrl,
        };
        return dbFactory.Create().InsertAsync(row, clock.Now(), operatorId, request.Id);
    }

    public async Task UpdateSmsChannelAsync(long? operatorId, SmsChannelSaveReqVO request)
    {
        var db = dbFactory.Create();
        var id = request.Id ?? throw ServiceException.Of(ErrorCodeConstants.SmsChannelNotExists);
        _ = await repository.SelectChannelAsync(db, id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.SmsChannelNotExists);
        await repository.UpdateChannelAsync(db, id, request, clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteSmsChannelAsync(long? operatorId, long id)
    {
        var db = dbFactory.Create();
        _ = await repository.SelectChannelAsync(db, id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.SmsChannelNotExists);
        await ValidateChannelHasNoTemplateAsync(db, id).ConfigureAwait(false);
        await repository.DeleteChannelsAsync(db, [id], clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteSmsChannelListAsync(long? operatorId, LongList ids)
    {
        var db = dbFactory.Create();
        foreach (var id in ids.Values)
        {
            await ValidateChannelHasNoTemplateAsync(db, id).ConfigureAwait(false);
        }
        await repository.DeleteChannelsAsync(db, ids.Values, clock.Now(), operatorId).ConfigureAwait(false);
    }

    private async Task ValidateChannelHasNoTemplateAsync(ISqlSugarClient db, long channelId)
    {
        if (await repository.CountTemplatesByChannelAsync(db, channelId).ConfigureAwait(false) > 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsChannelHasChildren);
        }
    }

    public async Task<SmsChannelRespVO?> GetSmsChannelAsync(long id)
    {
        var row = await repository.SelectChannelAsync(dbFactory.Create(), id).ConfigureAwait(false);
        return row is null ? null : SmsChannelRespVO.Of(row);
    }

    public async Task<PageResult<SmsChannelRespVO>> GetSmsChannelPageAsync(SmsChannelPageReqVO request) =>
        (await repository.SelectChannelPageAsync(dbFactory.Create(), request).ConfigureAwait(false)).Map(SmsChannelRespVO.Of);

    public async Task<List<SmsChannelSimpleRespVO>> GetSimpleSmsChannelListAsync()
    {
        var rows = await repository.SelectChannelListAsync(dbFactory.Create()).ConfigureAwait(false);
        return rows.Select(row => new SmsChannelSimpleRespVO { Id = row.Id, Signature = row.Signature, Code = row.Code }).ToList();
    }

    /// <summary>SmsChannelServiceImpl#getSmsClient：BeanUtils 把渠道复制成 SmsChannelProperties。</summary>
    private ISmsClient ClientOf(SmsChannelDO channel) => SmsClients.Create(
        new SmsChannelProperties(channel.Id, channel.Signature, channel.Code, channel.ApiKey, channel.ApiSecret, channel.CallbackUrl), clientOptions);

    /// <summary>SmsChannelServiceImpl#getSmsClient(id)：渠道不存在时 Java 空指针，按系统异常。</summary>
    private async Task<ISmsClient> ClientOfChannelAsync(ISqlSugarClient db, long channelId)
    {
        var channel = await repository.SelectChannelAsync(db, channelId).ConfigureAwait(false)
            ?? throw new InvalidOperationException($"短信渠道 {channelId} 不存在，无法创建客户端");
        return ClientOf(channel);
    }

    // ---------- 短信模板 ----------

    public async Task<long> CreateSmsTemplateAsync(long? operatorId, SmsTemplateSaveReqVO request)
    {
        var db = dbFactory.Create();
        var channel = await ValidateTemplateChannelAsync(db, request.ChannelId!.Value).ConfigureAwait(false);
        await ValidateTemplateCodeDuplicateAsync(db, null, request.Code!).ConfigureAwait(false);
        await ValidateApiTemplateAsync(db, request.ChannelId!.Value, request.ApiTemplateId!).ConfigureAwait(false);
        var row = new SmsTemplateDO
        {
            Id = request.Id ?? 0,
            Type = request.Type!.Value,
            Status = request.Status!.Value,
            Code = request.Code!,
            Name = request.Name!,
            Content = request.Content!,
            Params = NotifyTemplateParams.Encode(NotifyTemplateParams.Parse(request.Content!)),
            Remark = request.Remark,
            ApiTemplateId = request.ApiTemplateId!,
            ChannelId = request.ChannelId!.Value,
            ChannelCode = channel.Code,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    public async Task UpdateSmsTemplateAsync(long? operatorId, SmsTemplateSaveReqVO request)
    {
        var id = request.Id ?? throw ServiceException.Of(ErrorCodeConstants.SmsTemplateNotExists);
        var db = dbFactory.Create();
        _ = await repository.SelectTemplateAsync(db, id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.SmsTemplateNotExists);
        var channel = await ValidateTemplateChannelAsync(db, request.ChannelId!.Value).ConfigureAwait(false);
        await ValidateTemplateCodeDuplicateAsync(db, id, request.Code!).ConfigureAwait(false);
        await ValidateApiTemplateAsync(db, request.ChannelId!.Value, request.ApiTemplateId!).ConfigureAwait(false);
        await repository.UpdateTemplateAsync(db, id, request, channel.Code, clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteSmsTemplateAsync(long? operatorId, long id)
    {
        var db = dbFactory.Create();
        _ = await repository.SelectTemplateAsync(db, id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.SmsTemplateNotExists);
        await repository.DeleteTemplatesAsync(db, [id], clock.Now(), operatorId).ConfigureAwait(false);
    }

    public Task DeleteSmsTemplateListAsync(long? operatorId, LongList ids) =>
        repository.DeleteTemplatesAsync(dbFactory.Create(), ids.Values, clock.Now(), operatorId);

    public async Task<SmsTemplateRespVO?> GetSmsTemplateAsync(long id)
    {
        var row = await repository.SelectTemplateAsync(dbFactory.Create(), id).ConfigureAwait(false);
        return row is null ? null : SmsTemplateRespVO.Of(row);
    }

    public async Task<PageResult<SmsTemplateRespVO>> GetSmsTemplatePageAsync(SmsTemplatePageReqVO request) =>
        (await repository.SelectTemplatePageAsync(dbFactory.Create(), request).ConfigureAwait(false)).Map(SmsTemplateRespVO.Of);

    public async Task<List<SmsTemplateSimpleRespVO>> GetSimpleSmsTemplateListAsync()
    {
        var rows = await repository.SelectTemplateListByStatusAsync(dbFactory.Create(), SystemEnums.StatusEnable).ConfigureAwait(false);
        return rows.Select(row => new SmsTemplateSimpleRespVO { Id = row.Id, Name = row.Name, Code = row.Code }).ToList();
    }

    /// <summary>SmsTemplateServiceImpl#validateSmsChannel：渠道不存在、或状态为关闭时报错。</summary>
    private async Task<SmsChannelDO> ValidateTemplateChannelAsync(ISqlSugarClient db, long channelId)
    {
        var channel = await repository.SelectChannelAsync(db, channelId).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.SmsChannelNotExists);
        return channel.Status == SystemEnums.StatusDisable ? throw ServiceException.Of(ErrorCodeConstants.SmsChannelDisable) : channel;
    }

    /// <summary>SmsTemplateServiceImpl#validateSmsTemplateCodeDuplicate（selectByCode 为 selectOne）。</summary>
    private async Task ValidateTemplateCodeDuplicateAsync(ISqlSugarClient db, long? id, string code)
    {
        var found = await repository.SelectTemplateByCodeAsync(db, code).ConfigureAwait(false);
        if (found is not null && (id is null || found.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsTemplateCodeDuplicate, code);
        }
    }

    /// <summary>
    /// SmsTemplateServiceImpl#validateApiTemplate：建客户端失败（渠道配置不合法）按系统异常；查询渠道侧模板失败报 1_002_012_002（原因取
    /// ExceptionUtil.getRootCauseMessage）；查不到、审核中、不通过分别报错，其它审核状态按系统异常（Assert.equals）。
    /// </summary>
    private async Task ValidateApiTemplateAsync(ISqlSugarClient db, long channelId, string apiTemplateId)
    {
        var client = await ClientOfChannelAsync(db, channelId).ConfigureAwait(false);
        SmsTemplateResult? template;
        try
        {
            template = await client.GetSmsTemplateAsync(apiTemplateId, CancellationToken.None).ConfigureAwait(false);
        }
        catch (Exception exception) when (exception is JavaException or SmsChannelException)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsTemplateApiError, SmsJava.RootCauseMessage(exception));
        }
        if (template is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsTemplateApiNotFound);
        }
        switch (template.AuditStatus)
        {
            case SmsChannels.AuditChecking:
                throw ServiceException.Of(ErrorCodeConstants.SmsTemplateApiAuditChecking);
            case SmsChannels.AuditFail:
                throw ServiceException.Of(ErrorCodeConstants.SmsTemplateApiAuditFail, template.AuditReason ?? "null");
            case SmsChannels.AuditSuccess:
                return;
            default:
                throw new InvalidOperationException($"短信模板({apiTemplateId}) 审核状态({template.AuditStatus}) 不正确");
        }
    }

    // ---------- 发送 ----------

    public Task<long> SendSmsAsync(long? operatorId, SmsTemplateSendReqVO request) =>
        SendSingleSmsAsync(operatorId, request.Mobile!, null, SecurityConstants.UserTypeAdmin, request.TemplateCode!, request.TemplateParams, null);

    /// <summary>
    /// SmsSendServiceImpl#sendSingleSms：校验模板 → 渠道 → 手机号 → 模板参数；模板与渠道都开启时写 INIT 日志并在后台发送，否则写 IGNORE
    /// 日志、不发送。maskKey 非空时日志的正文与参数把该参数换成 <see cref="SmsTemplateParams.MaskedValue"/>（认证验证码），渠道照常收到原值；
    /// Java 原样记录。日志的渠道编码取实际发送的渠道（Java 取模板上冗余的渠道编码，渠道改编码后两者不同）。
    /// </summary>
    internal async Task<long> SendSingleSmsAsync(long? operatorId, string mobile, long? userId, int? userType, string templateCode,
        JsonValue? templateParams, string? maskKey)
    {
        var db = dbFactory.Create();
        var template = await repository.SelectTemplateByCodeAsync(db, templateCode).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.SmsSendTemplateNotExists);
        var channel = await repository.SelectChannelAsync(db, template.ChannelId).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.SmsChannelNotExists);
        if (mobile.Length == 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsSendMobileNotExists);
        }
        var parameters = SmsTemplateParams.Build(template, templateParams);
        var isSend = template.Status == SystemEnums.StatusEnable && channel.Status == SystemEnums.StatusEnable;
        var logParams = templateParams is not null && maskKey is not null
            ? templateParams.With(maskKey, JsonValue.OfString(SmsTemplateParams.MaskedValue))
            : templateParams;
        var row = new SmsLogDO
        {
            ChannelId = template.ChannelId,
            ChannelCode = channel.Code,
            TemplateId = template.Id,
            TemplateCode = template.Code,
            TemplateType = template.Type,
            TemplateContent = NotifyTemplateParams.Format(template.Content, logParams),
            // null 时插入不写该列，由数据库报 template_params 没有默认值
            TemplateParams = logParams is null || logParams.IsNull ? null : logParams.ToJson(),
            ApiTemplateId = template.ApiTemplateId,
            Mobile = mobile,
            UserId = userId,
            UserType = userType,
            SendStatus = isSend ? SmsStatus.SendInit : SmsStatus.SendIgnore,
            ReceiveStatus = SmsStatus.ReceiveInit,
        };
        var logId = await db.InsertAsync(row, clock.Now(), operatorId).ConfigureAwait(false);
        if (isSend)
        {
            var channelId = template.ChannelId;
            var apiTemplateId = template.ApiTemplateId;
            sendQueue.Run(logId, () => DoSendSmsAsync(logId, mobile, channelId, apiTemplateId, parameters));
        }
        return logId;
    }

    /// <summary>
    /// SmsSendServiceImpl#doSendSms（SmsSendConsumer 异步执行）：建不出客户端（渠道已删除、配置不合法）时只记日志，短信日志停在 INIT（同 Java，
    /// 异常在 try 之外）；发送出错记 EXCEPTION 与原因。
    /// </summary>
    private async Task DoSendSmsAsync(long logId, string mobile, long channelId, string apiTemplateId, List<SmsParam> parameters)
    {
        using var timeout = new CancellationTokenSource(SendTimeout);
        var db = dbFactory.Create();
        ISmsClient client;
        try
        {
            client = await ClientOfChannelAsync(db, channelId).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 后台任务：建不出客户端只记日志，同 Java
        catch (Exception exception)
#pragma warning restore CA1031
        {
            LogClientFailed(logger, logId, channelId, SmsJava.RootCauseMessage(exception));
            return;
        }
        try
        {
            var result = await client.SendSmsAsync(logId, mobile, apiTemplateId, parameters, timeout.Token).ConfigureAwait(false);
            await repository.UpdateSendResultAsync(db, logId, result.Success, result.ApiCode, result.ApiMsg, result.ApiRequestId, result.SerialNo,
                clock.Now()).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 后台任务：发送异常记到短信日志
        catch (Exception exception)
#pragma warning restore CA1031
        {
            var message = SmsJava.RootCauseMessage(exception);
            LogSendFailed(logger, logId, message);
            try
            {
                await repository.UpdateSendResultAsync(db, logId, false, "EXCEPTION", message, null, null, clock.Now()).ConfigureAwait(false);
            }
#pragma warning disable CA1031
            catch (Exception updateException)
#pragma warning restore CA1031
            {
                LogUpdateFailed(logger, logId, updateException.GetType().Name);
            }
        }
    }

    public async Task ReceiveSmsStatusAsync(string channelCode, string text)
    {
        // SmsClientFactoryImpl 构造时按渠道编码建的客户端（apiKey「default default」、apiSecret「default」），只用来解析回调
        var client = SmsClients.Create(new SmsChannelProperties(0, null, channelCode, "default default", "default", null), clientOptions);
        var results = client.ParseReceiveStatus(text);
        var db = dbFactory.Create();
        foreach (var result in results)
        {
            await UpdateReceiveResultAsync(db, channelCode, result).ConfigureAwait(false);
        }
    }

    /// <summary>
    /// SmsLogServiceImpl#updateSmsReceiveResult：报文没有日志编号（或为 0）时按流水号找日志（selectOne，找不到时跳过）；按编号更新，日志不存在时
    /// 不报错。查找与更新都限定日志的渠道编码为回调的渠道。
    /// </summary>
    private async Task UpdateReceiveResultAsync(ISqlSugarClient db, string channelCode, SmsReceiveResult result)
    {
        var status = result.Success == true ? SmsStatus.ReceiveSuccess : SmsStatus.ReceiveFailure;
        var id = result.LogId ?? 0;
        if (id == 0)
        {
            if (result.SerialNo is null)
            {
                return; // `api_serial_no = null` 匹配不到行
            }
            var found = await repository.SelectLogBySerialNoAsync(db, result.SerialNo, channelCode).ConfigureAwait(false);
            if (found is null)
            {
                return;
            }
            id = found.Id;
        }
        await repository.UpdateReceiveResultAsync(db, id, channelCode, status, result.ReceiveTime, result.ErrorCode, result.ErrorMsg, clock.Now())
            .ConfigureAwait(false);
    }

    // ---------- 日志 ----------

    public async Task<SmsLogRespVO?> GetSmsLogAsync(long id)
    {
        var row = await repository.SelectLogAsync(dbFactory.Create(), id).ConfigureAwait(false);
        return row is null ? null : SmsLogRespVO.Of(row);
    }

    public async Task<PageResult<SmsLogRespVO>> GetSmsLogPageAsync(SmsLogPageReqVO request) =>
        (await repository.SelectLogPageAsync(dbFactory.Create(), request).ConfigureAwait(false)).Map(SmsLogRespVO.Of);

    [LoggerMessage(Level = LogLevel.Error, Message = "[doSendSms][获得短信客户端失败] logId={LogId} channelId={ChannelId} error={Error}")]
    private static partial void LogClientFailed(ILogger logger, long logId, long channelId, string error);

    [LoggerMessage(Level = LogLevel.Error, Message = "[doSendSms][发送短信异常] logId={LogId} error={Error}")]
    private static partial void LogSendFailed(ILogger logger, long logId, string error);

    [LoggerMessage(Level = LogLevel.Error, Message = "[doSendSms][记录发送异常失败] logId={LogId} error={Error}")]
    private static partial void LogUpdateFailed(ILogger logger, long logId, string error);
}

/// <summary>
/// 短信的后台发送（Java SmsProducer → SmsSendConsumer 的 @Async）：每条一个任务，停止服务时等待进行中的发送结束（停止超时为止）。后台任务的
/// 异常只记录类型，不拖垮进程，日志停在 INIT。
/// </summary>
internal sealed partial class SmsSendQueue(ILogger<SmsSendQueue> logger) : Microsoft.Extensions.Hosting.IHostedService
{
    private readonly Lock _lock = new();
    private readonly HashSet<Task> _running = [];

    public void Run(long logId, Func<Task> send)
    {
        var task = Task.Run(async () =>
        {
            try
            {
                await send().ConfigureAwait(false);
            }
#pragma warning disable CA1031 // 后台任务不拖垮进程
            catch (Exception exception)
#pragma warning restore CA1031
            {
                LogUnexpected(logger, logId, exception.GetType().Name);
            }
        });
        lock (_lock)
        {
            _running.Add(task);
        }
        _ = task.ContinueWith(done =>
        {
            lock (_lock)
            {
                _running.Remove(done);
            }
        }, CancellationToken.None, TaskContinuationOptions.ExecuteSynchronously, TaskScheduler.Default);
    }

    /// <summary>等待进行中的后台发送结束，cancellationToken 结束时不再等待并返回 false。</summary>
    public async Task<bool> WaitAsync(CancellationToken cancellationToken)
    {
        Task[] running;
        lock (_lock)
        {
            running = [.. _running];
        }
        try
        {
            await Task.WhenAll(running).WaitAsync(cancellationToken).ConfigureAwait(false);
            return true;
        }
        catch (OperationCanceledException)
        {
            return false;
        }
    }

    public Task StartAsync(CancellationToken cancellationToken) => Task.CompletedTask;

    public Task StopAsync(CancellationToken cancellationToken) => WaitAsync(cancellationToken);

    [LoggerMessage(Level = LogLevel.Error, Message = "[doSendSms][后台发送异常] logId={LogId} type={Type}")]
    private static partial void LogUnexpected(ILogger logger, long logId, string type);
}
