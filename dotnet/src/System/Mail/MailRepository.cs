using SqlSugar;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Mail;

/// <summary>
/// 邮箱账号、邮件模板与邮件日志的查询，对应 Java MailAccountMapper、MailTemplateMapper、MailLogMapper（都是 @TenantIgnore，不带租户条件）。
/// </summary>
internal sealed class MailRepository
{
    // ---------- 账号 ----------

    public async Task<MailAccountDO?> SelectAccountAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<MailAccountDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    public Task<List<MailAccountDO>> SelectAccountListAsync(ISqlSugarClient db) =>
        db.QueryableNoTenant<MailAccountDO>().OrderBy(it => it.Id).ToListAsync();

    /// <summary>MailAccountMapper#selectPage：likeIfPresent(mail、username)，按 id 倒序。</summary>
    public Task<PageResult<MailAccountDO>> SelectAccountPageAsync(ISqlSugarClient db, MailAccountPageReqVO request) =>
        PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<MailAccountDO>()
                .WhereIF(StringUtils.HasText(request.Mail), it => it.Mail.Contains(request.Mail!))
                .WhereIF(StringUtils.HasText(request.Username), it => it.Username.Contains(request.Username!)),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));

    /// <summary>updateById：全部字段必写（已校验非 null）。</summary>
    public Task<int> UpdateAccountAsync(ISqlSugarClient db, long id, MailAccountSaveReqVO request, DateTime now, long? operatorId)
    {
        var mail = request.Mail!;
        var username = request.Username!;
        var password = request.Password!;
        var host = request.Host!;
        var port = request.Port!.Value;
        var sslEnable = request.SslEnable!.Value;
        var starttlsEnable = request.StarttlsEnable!.Value;
        var timeout = request.Timeout!.Value;
        return db.UpdateableNoTenant<MailAccountDO>()
            .SetColumns(it => it.Mail == mail)
            .SetColumns(it => it.Username == username)
            .SetColumns(it => it.Password == password)
            .SetColumns(it => it.Host == host)
            .SetColumns(it => it.Port == port)
            .SetColumns(it => it.SslEnable == sslEnable)
            .SetColumns(it => it.StarttlsEnable == starttlsEnable)
            .SetColumns(it => it.Timeout == timeout)
            .UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    public Task<int> DeleteAccountsAsync(ISqlSugarClient db, IReadOnlyList<long> ids, DateTime now, long? operatorId)
    {
        if (ids.Count == 0)
        {
            return Task.FromResult(0);
        }
        var list = ids.ToList();
        return db.UpdateableNoTenant<MailAccountDO>().Where(it => list.Contains(it.Id)).MarkDeletedAsync(now, operatorId);
    }

    // ---------- 模板 ----------

    public async Task<MailTemplateDO?> SelectTemplateAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<MailTemplateDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>MailTemplateMapper#selectByCode（selectOne）：多于一行时按系统异常（Java TooManyResultsException）。</summary>
    public async Task<MailTemplateDO?> SelectTemplateByCodeAsync(ISqlSugarClient db, string code)
    {
        var rows = await db.QueryableNoTenant<MailTemplateDO>().Where(it => it.Code == code).OrderBy(it => it.Id).Take(2).ToListAsync()
            .ConfigureAwait(false);
        return rows.Count switch
        {
            0 => null,
            1 => rows[0],
            _ => throw new InvalidOperationException("有多个未删除的同编码邮件模板"),
        };
    }

    public Task<int> CountTemplatesByAccountAsync(ISqlSugarClient db, long accountId) =>
        db.QueryableNoTenant<MailTemplateDO>().Where(it => it.AccountId == accountId).CountAsync();

    public Task<List<MailTemplateDO>> SelectTemplateListByStatusAsync(ISqlSugarClient db, int status) =>
        db.QueryableNoTenant<MailTemplateDO>().Where(it => it.Status == status).OrderBy(it => it.Id).ToListAsync();

    /// <summary>MailTemplateMapper#selectPage：eqIfPresent(status)、likeIfPresent(code、name)、eqIfPresent(accountId)、betweenIfPresent(createTime)，按 id 倒序。</summary>
    public Task<PageResult<MailTemplateDO>> SelectTemplatePageAsync(ISqlSugarClient db, MailTemplatePageReqVO request)
    {
        var (begin, end) = Range(request.CreateTime);
        return PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<MailTemplateDO>()
                .WhereIF(request.Status is not null, it => it.Status == request.Status)
                .WhereIF(StringUtils.HasText(request.Code), it => it.Code.Contains(request.Code!))
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(request.AccountId is not null, it => it.AccountId == request.AccountId)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));
    }

    /// <summary>updateById：nickname、remark 只写非 null 的值，其余必写（已校验非 null）；参数名从标题与内容解析。</summary>
    public Task<int> UpdateTemplateAsync(ISqlSugarClient db, long id, MailTemplateSaveReqVO request, DateTime now, long? operatorId)
    {
        var name = request.Name!;
        var code = request.Code!;
        var accountId = request.AccountId!.Value;
        var title = request.Title!;
        var content = request.Content!;
        var parameters = EncodeParams(title, content);
        var status = request.Status!.Value;
        var update = db.UpdateableNoTenant<MailTemplateDO>()
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.Code == code)
            .SetColumns(it => it.AccountId == accountId)
            .SetColumns(it => it.Title == title)
            .SetColumns(it => it.Content == content)
            .SetColumns(it => it.Params == parameters)
            .SetColumns(it => it.Status == status);
        if (request.Nickname is { } nickname)
        {
            update = update.SetColumns(it => it.Nickname == nickname);
        }
        if (request.Remark is { } remark)
        {
            update = update.SetColumns(it => it.Remark == remark);
        }
        return update.UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    /// <summary>参数名写库（JacksonTypeHandler，<c>List&lt;String&gt;</c>）。</summary>
    public static string EncodeParams(string title, string content) =>
        Notify.NotifyTemplateParams.Encode(MailTemplateParams.ParseTitleAndContent(title, content));

    public Task<int> DeleteTemplatesAsync(ISqlSugarClient db, IReadOnlyList<long> ids, DateTime now, long? operatorId)
    {
        if (ids.Count == 0)
        {
            return Task.FromResult(0);
        }
        var list = ids.ToList();
        return db.UpdateableNoTenant<MailTemplateDO>().Where(it => list.Contains(it.Id)).MarkDeletedAsync(now, operatorId);
    }

    // ---------- 日志 ----------

    public async Task<MailLogDO?> SelectLogAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<MailLogDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>
    /// MailLogMapper#selectPage：eqIfPresent(userId、userType、accountId、templateId、sendStatus)、betweenIfPresent(sendTime)；toMail 按 Hutool
    /// StrUtil.isNotBlank 非空白时按 MyBatisUtils.findInSet 精确匹配（值不去空白，按主库方言），按 id 倒序。
    /// </summary>
    public Task<PageResult<MailLogDO>> SelectLogPageAsync(ISqlSugarClient db, MailLogPageReqVO request)
    {
        var (begin, end) = Range(request.SendTime);
        var toMail = request.ToMail;
        return PageQueries.SelectPageAsync(
            () =>
            {
                var query = db.QueryableNoTenant<MailLogDO>()
                    .WhereIF(request.UserId is not null, it => it.UserId == request.UserId)
                    .WhereIF(request.UserType is not null, it => it.UserType == request.UserType)
                    .WhereIF(request.AccountId is not null, it => it.AccountId == request.AccountId)
                    .WhereIF(request.TemplateId is not null, it => it.TemplateId == request.TemplateId)
                    .WhereIF(request.SendStatus is not null, it => it.SendStatus == request.SendStatus)
                    .WhereIF(begin is not null, it => it.SendTime >= begin)
                    .WhereIF(end is not null, it => it.SendTime <= end);
                return StringUtils.IsBlank(toMail) ? query : query.Where(db.FindInSet("@toMail", "to_mails"), new { toMail });
            },
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));
    }

    /// <summary>
    /// MailLogServiceImpl#updateMailSendResult：成功写 SUCCESS 与 Message-ID，失败写 FAILURE 与原因；发送时间为当前时间。updater 为发起
    /// 发送的管理员（Java 的异步线程经 TransmittableThreadLocal 带着登录用户，同 Go）。
    /// </summary>
    public Task<int> UpdateSendResultAsync(ISqlSugarClient db, long id, string? messageId, string? exception, DateTime now, long? operatorId)
    {
        var update = db.UpdateableNoTenant<MailLogDO>().SetColumns(it => it.SendTime == now);
        if (exception is null)
        {
            update = update.SetColumns(it => it.SendStatus == MailSendStatus.Success).SetColumns(it => it.SendMessageId == messageId);
        }
        else
        {
            update = update.SetColumns(it => it.SendStatus == MailSendStatus.Failure).SetColumns(it => it.SendException == exception);
        }
        return update.UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    private static (DateTime? Begin, DateTime? End) Range(DateTime?[]? range) =>
        (range is { Length: > 0 } ? range[0] : null, range is { Length: > 1 } ? range[1] : null);
}
