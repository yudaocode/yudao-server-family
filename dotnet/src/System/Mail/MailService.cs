using Microsoft.Extensions.Logging;
using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Security;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;
using Yudao.Module.System.User;

namespace Yudao.Module.System.Mail;

/// <summary>
/// 邮箱账号、邮件模板、邮件日志与发送，对应 Java MailAccountServiceImpl、MailTemplateServiceImpl、MailLogServiceImpl、MailSendServiceImpl。
/// 三张表都标注 @TenantIgnore，密码明文存取（同 Java）。Java 按编号缓存账号（Redis mail_account）、按编码缓存模板（Redis mail_template），
/// 修改、删除时清理；这里每次查库，经接口的结果相同（dotnet/AGENTS.md 第 13 节）。
/// </summary>
public interface IMailService
{
    Task<long> CreateMailAccountAsync(long? operatorId, MailAccountSaveReqVO request);

    /// <summary>MailAccountServiceImpl#updateMailAccount：id 为 null 时查不到，报账号不存在。</summary>
    Task UpdateMailAccountAsync(long? operatorId, MailAccountSaveReqVO request);

    /// <summary>MailAccountServiceImpl#deleteMailAccount：先校验存在，再校验没有模板使用该账号。</summary>
    Task DeleteMailAccountAsync(long? operatorId, long id);

    /// <summary>MailAccountServiceImpl#deleteMailAccountList：不校验存在，逐个校验没有模板使用，空集合不删。</summary>
    Task DeleteMailAccountListAsync(long? operatorId, LongList ids);

    Task<MailAccountRespVO?> GetMailAccountAsync(long id);

    Task<PageResult<MailAccountRespVO>> GetMailAccountPageAsync(MailAccountPageReqVO request);

    /// <summary>全部账号，按主键顺序。</summary>
    Task<List<MailAccountSimpleRespVO>> GetSimpleMailAccountListAsync();

    /// <summary>MailTemplateServiceImpl#createMailTemplate：编码唯一，不校验账号是否存在；参数名从标题与内容解析。</summary>
    Task<long> CreateMailTemplateAsync(long? operatorId, MailTemplateSaveReqVO request);

    /// <summary>MailTemplateServiceImpl#updateMailTemplate：校验存在 → 编码唯一；nickname、remark 为 null 时不写。</summary>
    Task UpdateMailTemplateAsync(long? operatorId, MailTemplateSaveReqVO request);

    Task DeleteMailTemplateAsync(long? operatorId, long id);

    /// <summary>MailTemplateServiceImpl#deleteMailTemplateList：不校验存在，空集合不删。</summary>
    Task DeleteMailTemplateListAsync(long? operatorId, LongList ids);

    Task<MailTemplateRespVO?> GetMailTemplateAsync(long id);

    Task<PageResult<MailTemplateRespVO>> GetMailTemplatePageAsync(MailTemplatePageReqVO request);

    /// <summary>开启的模板，按主键顺序。</summary>
    Task<List<MailTemplateSimpleRespVO>> GetSimpleMailTemplateListAsync();

    /// <summary>
    /// MailTemplateController#sendMail → MailSendServiceImpl#sendSingleMailToAdmin：按当前管理员发送（userId 为登录用户），管理员的邮箱按请求
    /// 租户读取、不套数据权限。
    /// </summary>
    Task<long> SendMailAsync(long? operatorId, TenantScope tenant, MailTemplateSendReqVO request);

    Task<MailLogRespVO?> GetMailLogAsync(long id);

    Task<PageResult<MailLogRespVO>> GetMailLogPageAsync(MailLogPageReqVO request);
}

/// <summary>邮件的发送状态（MailSendStatusEnum）。</summary>
internal static class MailSendStatus
{
    public const int Init = 0;
    public const int Success = 10;
    public const int Failure = 20;
    public const int Ignore = 30;
}

/// <summary><see cref="IMailService"/> 的实现。没有事务，与 Java 相同。</summary>
internal sealed partial class MailService(
    DbFactory dbFactory,
    MailRepository repository,
    MailSendQueue sendQueue,
    MailSmtpOptions smtpOptions,
    AdminUserService users,
    AppClock clock,
    ILogger<MailService> logger) : IMailService
{
    // ---------- 邮箱账号 ----------

    public Task<long> CreateMailAccountAsync(long? operatorId, MailAccountSaveReqVO request)
    {
        var row = new MailAccountDO
        {
            Id = request.Id ?? 0,
            Mail = request.Mail!,
            Username = request.Username!,
            Password = request.Password!,
            Host = request.Host!,
            Port = request.Port!.Value,
            SslEnable = request.SslEnable!.Value,
            StarttlsEnable = request.StarttlsEnable!.Value,
            Timeout = request.Timeout!.Value,
        };
        return dbFactory.Create().InsertAsync(row, clock.Now(), operatorId, request.Id);
    }

    public async Task UpdateMailAccountAsync(long? operatorId, MailAccountSaveReqVO request)
    {
        var db = dbFactory.Create();
        var id = request.Id ?? throw ServiceException.Of(ErrorCodeConstants.MailAccountNotExists);
        _ = await repository.SelectAccountAsync(db, id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.MailAccountNotExists);
        await repository.UpdateAccountAsync(db, id, request, clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteMailAccountAsync(long? operatorId, long id)
    {
        var db = dbFactory.Create();
        _ = await repository.SelectAccountAsync(db, id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.MailAccountNotExists);
        await ValidateAccountHasNoTemplateAsync(db, id).ConfigureAwait(false);
        await repository.DeleteAccountsAsync(db, [id], clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteMailAccountListAsync(long? operatorId, LongList ids)
    {
        var db = dbFactory.Create();
        foreach (var id in ids.Values)
        {
            await ValidateAccountHasNoTemplateAsync(db, id).ConfigureAwait(false);
        }
        await repository.DeleteAccountsAsync(db, ids.Values, clock.Now(), operatorId).ConfigureAwait(false);
    }

    private async Task ValidateAccountHasNoTemplateAsync(ISqlSugarClient db, long accountId)
    {
        if (await repository.CountTemplatesByAccountAsync(db, accountId).ConfigureAwait(false) > 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.MailAccountRelateTemplateExists);
        }
    }

    public async Task<MailAccountRespVO?> GetMailAccountAsync(long id)
    {
        var row = await repository.SelectAccountAsync(dbFactory.Create(), id).ConfigureAwait(false);
        return row is null ? null : MailAccountRespVO.Of(row);
    }

    public async Task<PageResult<MailAccountRespVO>> GetMailAccountPageAsync(MailAccountPageReqVO request) =>
        (await repository.SelectAccountPageAsync(dbFactory.Create(), request).ConfigureAwait(false)).Map(MailAccountRespVO.Of);

    public async Task<List<MailAccountSimpleRespVO>> GetSimpleMailAccountListAsync()
    {
        var rows = await repository.SelectAccountListAsync(dbFactory.Create()).ConfigureAwait(false);
        return rows.Select(row => new MailAccountSimpleRespVO { Id = row.Id, Mail = row.Mail }).ToList();
    }

    // ---------- 邮件模板 ----------

    public async Task<long> CreateMailTemplateAsync(long? operatorId, MailTemplateSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidateCodeUniqueAsync(db, null, request.Code!).ConfigureAwait(false);
        var row = new MailTemplateDO
        {
            Id = request.Id ?? 0,
            Name = request.Name!,
            Code = request.Code!,
            AccountId = request.AccountId!.Value,
            Nickname = request.Nickname,
            Title = request.Title!,
            Content = request.Content!,
            Params = MailRepository.EncodeParams(request.Title!, request.Content!),
            Status = request.Status!.Value,
            Remark = request.Remark,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    public async Task UpdateMailTemplateAsync(long? operatorId, MailTemplateSaveReqVO request)
    {
        var id = request.Id ?? throw ServiceException.Of(ErrorCodeConstants.MailTemplateNotExists);
        var db = dbFactory.Create();
        _ = await repository.SelectTemplateAsync(db, id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.MailTemplateNotExists);
        await ValidateCodeUniqueAsync(db, id, request.Code!).ConfigureAwait(false);
        await repository.UpdateTemplateAsync(db, id, request, clock.Now(), operatorId).ConfigureAwait(false);
    }

    /// <summary>MailTemplateServiceImpl#validateCodeUnique（selectByCode 为 selectOne，多行时按系统异常）。</summary>
    private async Task ValidateCodeUniqueAsync(ISqlSugarClient db, long? id, string code)
    {
        var found = await repository.SelectTemplateByCodeAsync(db, code).ConfigureAwait(false);
        if (found is not null && (id is null || found.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.MailTemplateCodeExists, code);
        }
    }

    public async Task DeleteMailTemplateAsync(long? operatorId, long id)
    {
        var db = dbFactory.Create();
        _ = await repository.SelectTemplateAsync(db, id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.MailTemplateNotExists);
        await repository.DeleteTemplatesAsync(db, [id], clock.Now(), operatorId).ConfigureAwait(false);
    }

    public Task DeleteMailTemplateListAsync(long? operatorId, LongList ids) =>
        repository.DeleteTemplatesAsync(dbFactory.Create(), ids.Values, clock.Now(), operatorId);

    public async Task<MailTemplateRespVO?> GetMailTemplateAsync(long id)
    {
        var row = await repository.SelectTemplateAsync(dbFactory.Create(), id).ConfigureAwait(false);
        return row is null ? null : MailTemplateRespVO.Of(row);
    }

    public async Task<PageResult<MailTemplateRespVO>> GetMailTemplatePageAsync(MailTemplatePageReqVO request) =>
        (await repository.SelectTemplatePageAsync(dbFactory.Create(), request).ConfigureAwait(false)).Map(MailTemplateRespVO.Of);

    public async Task<List<MailTemplateSimpleRespVO>> GetSimpleMailTemplateListAsync()
    {
        var rows = await repository.SelectTemplateListByStatusAsync(dbFactory.Create(), SystemEnums.StatusEnable).ConfigureAwait(false);
        return rows.Select(row => new MailTemplateSimpleRespVO { Id = row.Id, Name = row.Name, Code = row.Code }).ToList();
    }

    // ---------- 发送 ----------

    public Task<long> SendMailAsync(long? operatorId, TenantScope tenant, MailTemplateSendReqVO request) =>
        SendSingleMailAsync(operatorId, request.ToMails, request.CcMails, request.BccMails, operatorId, SecurityConstants.UserTypeAdmin,
            tenant, request.TemplateCode!, request.TemplateParams);

    /// <summary>
    /// MailSendServiceImpl#sendSingleMail：模板 → 账号 → 参数；用户自己的邮箱（合法时）排在收件人最前，非法邮箱按 Hutool Validator.isEmail
    /// 丢弃并去重；没有收件人时报 1_002_025_001。模板开启时写 INIT 日志并在后台发送，否则写 IGNORE 日志不发送。日志的 template_title 是模板
    /// 原标题，正文是替换参数并经 Jsoup 处理后的 HTML。
    /// </summary>
    private async Task<long> SendSingleMailAsync(long? operatorId, IEnumerable<string?>? toMails, IEnumerable<string?>? ccMails,
        IEnumerable<string?>? bccMails, long? userId, int? userType, TenantScope tenant, string templateCode, JsonValue? templateParams)
    {
        var db = dbFactory.Create();
        var template = await repository.SelectTemplateByCodeAsync(db, templateCode).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.MailTemplateNotExists);
        var account = await repository.SelectAccountAsync(db, template.AccountId).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.MailAccountNotExists);
        MailTemplateParams.Validate(template, templateParams);
        string? userMail = null;
        if (userId is { } uid && userType == SecurityConstants.UserTypeAdmin)
        {
            // MailSendServiceImpl#getUserMail：会员不在首版范围内
            userMail = (await users.GetUserAsync(db, tenant, uid).ConfigureAwait(false))?.Email;
        }
        var toSet = new MailAddressSet();
        toSet.AddValid([userMail]);
        toSet.AddValid(toMails);
        var ccSet = new MailAddressSet();
        ccSet.AddValid(ccMails);
        var bccSet = new MailAddressSet();
        bccSet.AddValid(bccMails);
        var (to, cc, bcc) = (toSet.Items, ccSet.Items, bccSet.Items);
        if (to.Count == 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.MailSendMailNotExists);
        }
        var isSend = template.Status == SystemEnums.StatusEnable;
        var title = MailTemplateParams.FormatTitle(template.Title, templateParams);
        var content = MailTemplateParams.FormatContent(template.Content, templateParams);
        var row = new MailLogDO
        {
            UserId = userId,
            UserType = userType,
            ToMails = string.Join(',', to),
            CcMails = string.Join(',', cc),
            BccMails = string.Join(',', bcc),
            AccountId = account.Id,
            FromMail = account.Mail,
            TemplateId = template.Id,
            TemplateCode = template.Code,
            TemplateNickname = template.Nickname,
            TemplateTitle = template.Title,
            TemplateContent = content,
            // null 时插入不写该列，由数据库报 template_params 没有默认值（NOT_NULL 字段策略）
            TemplateParams = templateParams is null || templateParams.IsNull ? null : templateParams.ToJson(),
            SendStatus = isSend ? MailSendStatus.Init : MailSendStatus.Ignore,
        };
        var logId = await db.InsertAsync(row, clock.Now(), operatorId).ConfigureAwait(false);
        if (isSend)
        {
            var message = new Outgoing(logId, account.Id, template.Nickname, title, content, to, cc, bcc);
            sendQueue.Run(logId, stopping => DoSendMailAsync(operatorId, message, stopping));
        }
        return logId;
    }

    /// <summary>MailSendMessage：后台发送需要的内容。</summary>
    private sealed record Outgoing(long LogId, long AccountId, string? Nickname, string Title, string Content,
        IReadOnlyList<string> To, IReadOnlyList<string> Cc, IReadOnlyList<string> Bcc);

    /// <summary>
    /// MailSendServiceImpl#buildMailAccount 加上 Hutool 6.0.0-M22 MailAccount#defaultIfEmpty 的回退：用户名为 StrUtil.isBlank 时用发件邮箱，
    /// 主机为空白时用 <c>smtp.</c> 加发件邮箱 <c>@</c> 之后的部分（同 Go）。
    /// </summary>
    internal static MailSmtpAccount SmtpAccountOf(MailAccountDO account)
    {
        var host = StringUtils.IsBlank(account.Host) ? "smtp." + account.Mail[(account.Mail.IndexOf('@', StringComparison.Ordinal) + 1)..] : account.Host;
        var username = StringUtils.IsBlank(account.Username) ? account.Mail : account.Username;
        return new MailSmtpAccount(host, account.Port, username, account.Password, account.SslEnable, account.StarttlsEnable, account.Timeout);
    }

    /// <summary>
    /// MailSendServiceImpl#doSendMail：重新读取账号（读不到时 Java 在 try 之外抛出，日志停在 INIT）；发送成功写 SUCCESS 与 Message-ID，失败写
    /// FAILURE 与固定格式的原因。停止服务取消的发送不写结果，日志保持 INIT；已经得到结果的照常写库。
    /// </summary>
    private async Task DoSendMailAsync(long? operatorId, Outgoing message, CancellationToken stopping)
    {
        var db = dbFactory.Create();
        MailAccountDO? account;
        try
        {
            account = await repository.SelectAccountAsync(db, message.AccountId).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 后台任务：读不到账号只记日志，同 Java
        catch (Exception exception)
#pragma warning restore CA1031
        {
            LogAccountFailed(logger, message.LogId, exception.GetType().Name);
            return;
        }
        if (account is null)
        {
            LogAccountFailed(logger, message.LogId, "邮箱账号不存在");
            return;
        }
        var now = DateTimeOffset.FromUnixTimeMilliseconds(clock.NowMillis());
        var envelope = new MailEnvelope(string.IsNullOrEmpty(message.Nickname) ? "" : message.Nickname, account.Mail, message.To, message.Cc,
            message.Bcc, message.Title, message.Content, TimeZoneInfo.ConvertTime(now, clock.TimeZone));
        string? messageId = null;
        string? failure = null;
        try
        {
            messageId = await MailSmtp.SendAsync(smtpOptions, SmtpAccountOf(account), envelope, stopping).ConfigureAwait(false);
        }
        catch (MailSendException exception)
        {
            if (stopping.IsCancellationRequested)
            {
                LogStopped(logger, message.LogId);
                return;
            }
            failure = exception.Message;
            LogSendFailed(logger, message.LogId, failure);
        }
        try
        {
            await repository.UpdateSendResultAsync(db, message.LogId, messageId, failure, clock.Now(), operatorId).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 后台任务：写结果失败只记日志
        catch (Exception exception)
#pragma warning restore CA1031
        {
            LogUpdateFailed(logger, message.LogId, exception.GetType().Name);
        }
    }

    // ---------- 日志 ----------

    public async Task<MailLogRespVO?> GetMailLogAsync(long id)
    {
        var row = await repository.SelectLogAsync(dbFactory.Create(), id).ConfigureAwait(false);
        return row is null ? null : MailLogRespVO.Of(row);
    }

    public async Task<PageResult<MailLogRespVO>> GetMailLogPageAsync(MailLogPageReqVO request) =>
        (await repository.SelectLogPageAsync(dbFactory.Create(), request).ConfigureAwait(false)).Map(MailLogRespVO.Of);

    [LoggerMessage(Level = LogLevel.Error, Message = "[doSendMail][读取邮箱账号失败] logId={LogId} error={Error}")]
    private static partial void LogAccountFailed(ILogger logger, long logId, string error);

    [LoggerMessage(Level = LogLevel.Warning, Message = "[doSendMail][发送邮件失败] logId={LogId} error={Error}")]
    private static partial void LogSendFailed(ILogger logger, long logId, string error);

    [LoggerMessage(Level = LogLevel.Warning, Message = "[doSendMail][停止服务，发送中断，日志保持 INIT] logId={LogId}")]
    private static partial void LogStopped(ILogger logger, long logId);

    [LoggerMessage(Level = LogLevel.Error, Message = "[doSendMail][更新邮件日志失败] logId={LogId} error={Error}")]
    private static partial void LogUpdateFailed(ILogger logger, long logId, string error);
}

/// <summary>
/// 邮件的后台发送（Java MailProducer → MailSendConsumer 的 @Async）：每封一个任务，不随请求取消。停止服务时等待进行中的发送；停止时限到了
/// 就取消它们（关闭 SMTP 连接，日志保持 INIT，与 Java 进程退出时一样），再最多等 1 秒收尾。后台任务的异常只记录类型，不拖垮进程。
/// 停止（或释放）时先封闭入队：HTTP 排空超过宿主停止期限、请求在停止之后才写完日志时，迟到的发送不再派发，记一条警告，日志保持 INIT。
/// </summary>
internal sealed partial class MailSendQueue(ILogger<MailSendQueue> logger) : Microsoft.Extensions.Hosting.IHostedService, IDisposable
{
    /// <summary>取消后台发送后，再等它们收尾的时间。</summary>
    private static readonly TimeSpan StopGrace = TimeSpan.FromSeconds(1);

    private readonly Lock _lock = new();
    private readonly HashSet<Task> _running = [];
    private readonly CancellationTokenSource _stopping = new();
    private bool _closed;

    /// <summary>派发一封邮件的后台发送；队列已停止时不派发（返回前记警告）。</summary>
    public void Run(long logId, Func<CancellationToken, Task> send)
    {
        Task task;
        lock (_lock)
        {
            if (_closed)
            {
                LogRejected(logger, logId);
                return;
            }
            var token = _stopping.Token;
            task = Task.Run(async () =>
            {
                try
                {
                    await send(token).ConfigureAwait(false);
                }
#pragma warning disable CA1031 // 后台任务不拖垮进程
                catch (Exception exception)
#pragma warning restore CA1031
                {
                    LogUnexpected(logger, logId, exception.GetType().Name);
                }
            }, CancellationToken.None);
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

    /// <summary>等待进行中的后台发送结束；cancellationToken 结束时取消它们，再最多等 1 秒，返回 false。</summary>
    public async Task<bool> WaitAsync(CancellationToken cancellationToken)
    {
        Task all;
        lock (_lock)
        {
            all = Task.WhenAll([.. _running]);
        }
        try
        {
            await all.WaitAsync(cancellationToken).ConfigureAwait(false);
            return true;
        }
        catch (OperationCanceledException)
        {
            // 时限到了，取消进行中的发送
        }
        await _stopping.CancelAsync().ConfigureAwait(false);
        try
        {
            await all.WaitAsync(StopGrace, CancellationToken.None).ConfigureAwait(false);
        }
        catch (TimeoutException)
        {
            // 收尾超时，不再等待
        }
        return false;
    }

    public Task StartAsync(CancellationToken cancellationToken) => Task.CompletedTask;

    /// <summary>先封闭入队，再等待进行中的发送（见 <see cref="WaitAsync"/>）。</summary>
    public Task StopAsync(CancellationToken cancellationToken)
    {
        Close();
        return WaitAsync(cancellationToken);
    }

    public void Dispose()
    {
        Close();
        _stopping.Dispose();
    }

    private void Close()
    {
        lock (_lock)
        {
            _closed = true;
        }
    }

    [LoggerMessage(Level = LogLevel.Error, Message = "[doSendMail][后台发送异常] logId={LogId} type={Type}")]
    private static partial void LogUnexpected(ILogger logger, long logId, string type);

    [LoggerMessage(Level = LogLevel.Warning, Message = "[doSendMail][服务停止后不再派发，日志保持 INIT] logId={LogId}")]
    private static partial void LogRejected(ILogger logger, long logId);
}
