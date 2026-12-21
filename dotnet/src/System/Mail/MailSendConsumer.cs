using Microsoft.Extensions.Logging;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Mail;

/// <summary>已渲染的邮件。投递时重新读取账号，日志不输出收件人或正文。</summary>
internal sealed record MailSendMessage(long? OperatorId, long LogId, long AccountId, string? Nickname, string Title, string Content,
    IReadOnlyList<string> To, IReadOnlyList<string> Cc, IReadOnlyList<string> Bcc)
{
    public override string ToString() => $"MailSendMessage(LogId={LogId})";
}

/// <summary>本地事件只负责入队，SMTP 投递与停机等待由托管队列协调。</summary>
internal sealed partial class MailSendConsumer(
    MailSendQueue sendQueue,
    DbFactory dbFactory,
    MailRepository repository,
    MailSmtpOptions smtpOptions,
    AppClock clock,
    ILogger<MailSendConsumer> logger)
{
    public void Handle(MailSendMessage message) =>
        sendQueue.Run(message.LogId, stopping => DoSendMailAsync(message, stopping));

    /// <summary>
    /// MailSendServiceImpl#doSendMail：重新读取账号（读不到时 Java 在 try 之外抛出，日志停在 INIT）；发送成功写 SUCCESS 与 Message-ID，失败写
    /// FAILURE 与固定格式的原因。停止服务取消的发送不写结果，日志保持 INIT；已经得到结果的照常写库。
    /// </summary>
    private async Task DoSendMailAsync(MailSendMessage message, CancellationToken stopping)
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
            messageId = await MailSmtp.SendAsync(smtpOptions, MailService.SmtpAccountOf(account), envelope, stopping).ConfigureAwait(false);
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
            await repository.UpdateSendResultAsync(db, message.LogId, messageId, failure, clock.Now(), message.OperatorId).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 后台任务：写结果失败只记日志
        catch (Exception exception)
#pragma warning restore CA1031
        {
            LogUpdateFailed(logger, message.LogId, exception.GetType().Name);
        }
    }

    [LoggerMessage(Level = LogLevel.Error, Message = "[doSendMail][读取邮箱账号失败] logId={LogId} error={Error}")]
    private static partial void LogAccountFailed(ILogger logger, long logId, string error);

    [LoggerMessage(Level = LogLevel.Warning, Message = "[doSendMail][发送邮件失败] logId={LogId} error={Error}")]
    private static partial void LogSendFailed(ILogger logger, long logId, string error);

    [LoggerMessage(Level = LogLevel.Warning, Message = "[doSendMail][停止服务，发送中断，日志保持 INIT] logId={LogId}")]
    private static partial void LogStopped(ILogger logger, long logId);

    [LoggerMessage(Level = LogLevel.Error, Message = "[doSendMail][更新邮件日志失败] logId={LogId} error={Error}")]
    private static partial void LogUpdateFailed(ILogger logger, long logId, string error);
}
