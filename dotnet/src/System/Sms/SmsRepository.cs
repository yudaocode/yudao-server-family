using SqlSugar;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;
using Yudao.Module.System.Notify;

namespace Yudao.Module.System.Sms;

/// <summary>
/// 短信渠道、模板、日志与验证码的查询，对应 Java SmsChannelMapper、SmsTemplateMapper、SmsLogMapper、SmsCodeMapper（都是 @TenantIgnore，不带租户
/// 条件）。
/// </summary>
internal sealed class SmsRepository
{
    // ---------- 渠道 ----------

    public async Task<SmsChannelDO?> SelectChannelAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<SmsChannelDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    public Task<List<SmsChannelDO>> SelectChannelListAsync(ISqlSugarClient db) =>
        db.QueryableNoTenant<SmsChannelDO>().OrderBy(it => it.Id).ToListAsync();

    /// <summary>SmsChannelMapper#selectPage：likeIfPresent(signature)、eqIfPresent(status)、betweenIfPresent(createTime)，按 id 倒序。</summary>
    public Task<PageResult<SmsChannelDO>> SelectChannelPageAsync(ISqlSugarClient db, SmsChannelPageReqVO request)
    {
        var (begin, end) = Range(request.CreateTime);
        return PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<SmsChannelDO>()
                .WhereIF(StringUtils.HasText(request.Signature), it => it.Signature.Contains(request.Signature!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));
    }

    /// <summary>updateById：signature、code、status、api_key 必写（已校验非 null），remark、api_secret、callback_url 只写非 null 的值。</summary>
    public Task<int> UpdateChannelAsync(ISqlSugarClient db, long id, SmsChannelSaveReqVO request, DateTime now, long? operatorId)
    {
        var signature = request.Signature!;
        var code = request.Code!;
        var status = request.Status!.Value;
        var apiKey = request.ApiKey!;
        var update = db.UpdateableNoTenant<SmsChannelDO>()
            .SetColumns(it => it.Signature == signature)
            .SetColumns(it => it.Code == code)
            .SetColumns(it => it.Status == status)
            .SetColumns(it => it.ApiKey == apiKey);
        if (request.Remark is { } remark)
        {
            update = update.SetColumns(it => it.Remark == remark);
        }
        if (request.ApiSecret is { } apiSecret)
        {
            update = update.SetColumns(it => it.ApiSecret == apiSecret);
        }
        if (request.CallbackUrl is { } callbackUrl)
        {
            update = update.SetColumns(it => it.CallbackUrl == callbackUrl);
        }
        return update.UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    public Task<int> DeleteChannelsAsync(ISqlSugarClient db, IReadOnlyList<long> ids, DateTime now, long? operatorId)
    {
        if (ids.Count == 0)
        {
            return Task.FromResult(0);
        }
        var list = ids.ToList();
        return db.UpdateableNoTenant<SmsChannelDO>().Where(it => list.Contains(it.Id)).MarkDeletedAsync(now, operatorId);
    }

    // ---------- 模板 ----------

    public async Task<SmsTemplateDO?> SelectTemplateAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<SmsTemplateDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>SmsTemplateMapper#selectByCode（selectOne）：多于一行时按系统异常（Java TooManyResultsException）。</summary>
    public async Task<SmsTemplateDO?> SelectTemplateByCodeAsync(ISqlSugarClient db, string code)
    {
        var rows = await db.QueryableNoTenant<SmsTemplateDO>().Where(it => it.Code == code).OrderBy(it => it.Id).Take(2).ToListAsync()
            .ConfigureAwait(false);
        return rows.Count switch
        {
            0 => null,
            1 => rows[0],
            _ => throw new InvalidOperationException("有多个未删除的同编码短信模板"),
        };
    }

    public Task<int> CountTemplatesByChannelAsync(ISqlSugarClient db, long channelId) =>
        db.QueryableNoTenant<SmsTemplateDO>().Where(it => it.ChannelId == channelId).CountAsync();

    public Task<List<SmsTemplateDO>> SelectTemplateListByStatusAsync(ISqlSugarClient db, int status) =>
        db.QueryableNoTenant<SmsTemplateDO>().Where(it => it.Status == status).OrderBy(it => it.Id).ToListAsync();

    /// <summary>
    /// SmsTemplateMapper#selectPage：eqIfPresent(type、status、channelId)、likeIfPresent(code、content、apiTemplateId)、
    /// betweenIfPresent(createTime)，按 id 倒序。
    /// </summary>
    public Task<PageResult<SmsTemplateDO>> SelectTemplatePageAsync(ISqlSugarClient db, SmsTemplatePageReqVO request)
    {
        var (begin, end) = Range(request.CreateTime);
        return PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<SmsTemplateDO>()
                .WhereIF(request.Type is not null, it => it.Type == request.Type)
                .WhereIF(request.Status is not null, it => it.Status == request.Status)
                .WhereIF(StringUtils.HasText(request.Code), it => it.Code.Contains(request.Code!))
                .WhereIF(StringUtils.HasText(request.Content), it => it.Content.Contains(request.Content!))
                .WhereIF(StringUtils.HasText(request.ApiTemplateId), it => it.ApiTemplateId.Contains(request.ApiTemplateId!))
                .WhereIF(request.ChannelId is not null, it => it.ChannelId == request.ChannelId)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));
    }

    /// <summary>updateById：除 remark 外都必写（已校验非 null），参数名从内容解析，渠道编码取自渠道；remark 只写非 null 的值。</summary>
    public Task<int> UpdateTemplateAsync(ISqlSugarClient db, long id, SmsTemplateSaveReqVO request, string channelCode, DateTime now,
        long? operatorId)
    {
        var type = request.Type!.Value;
        var status = request.Status!.Value;
        var code = request.Code!;
        var name = request.Name!;
        var content = request.Content!;
        var parameters = NotifyTemplateParams.Encode(NotifyTemplateParams.Parse(content));
        var apiTemplateId = request.ApiTemplateId!;
        var channelId = request.ChannelId!.Value;
        var update = db.UpdateableNoTenant<SmsTemplateDO>()
            .SetColumns(it => it.Type == type)
            .SetColumns(it => it.Status == status)
            .SetColumns(it => it.Code == code)
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.Content == content)
            .SetColumns(it => it.Params == parameters)
            .SetColumns(it => it.ApiTemplateId == apiTemplateId)
            .SetColumns(it => it.ChannelId == channelId)
            .SetColumns(it => it.ChannelCode == channelCode);
        if (request.Remark is { } remark)
        {
            update = update.SetColumns(it => it.Remark == remark);
        }
        return update.UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    public Task<int> DeleteTemplatesAsync(ISqlSugarClient db, IReadOnlyList<long> ids, DateTime now, long? operatorId)
    {
        if (ids.Count == 0)
        {
            return Task.FromResult(0);
        }
        var list = ids.ToList();
        return db.UpdateableNoTenant<SmsTemplateDO>().Where(it => list.Contains(it.Id)).MarkDeletedAsync(now, operatorId);
    }

    // ---------- 日志 ----------

    public async Task<SmsLogDO?> SelectLogAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<SmsLogDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>SmsLogMapper#selectByApiSerialNo（selectOne），另限定日志的渠道编码。</summary>
    public async Task<SmsLogDO?> SelectLogBySerialNoAsync(ISqlSugarClient db, string serialNo, string channelCode)
    {
        var rows = await db.QueryableNoTenant<SmsLogDO>().Where(it => it.ApiSerialNo == serialNo && it.ChannelCode == channelCode)
            .OrderBy(it => it.Id).Take(2).ToListAsync().ConfigureAwait(false);
        return rows.Count switch
        {
            0 => null,
            1 => rows[0],
            _ => throw new InvalidOperationException("有多个同流水号的短信日志"),
        };
    }

    /// <summary>
    /// SmsLogMapper#selectPage：eqIfPresent(channelId、templateId、sendStatus、receiveStatus)、likeIfPresent(mobile)、
    /// betweenIfPresent(sendTime、receiveTime)，按 id 倒序。
    /// </summary>
    public Task<PageResult<SmsLogDO>> SelectLogPageAsync(ISqlSugarClient db, SmsLogPageReqVO request)
    {
        var (sendBegin, sendEnd) = Range(request.SendTime);
        var (receiveBegin, receiveEnd) = Range(request.ReceiveTime);
        return PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<SmsLogDO>()
                .WhereIF(request.ChannelId is not null, it => it.ChannelId == request.ChannelId)
                .WhereIF(request.TemplateId is not null, it => it.TemplateId == request.TemplateId)
                .WhereIF(StringUtils.HasText(request.Mobile), it => it.Mobile.Contains(request.Mobile!))
                .WhereIF(request.SendStatus is not null, it => it.SendStatus == request.SendStatus)
                .WhereIF(sendBegin is not null, it => it.SendTime >= sendBegin)
                .WhereIF(sendEnd is not null, it => it.SendTime <= sendEnd)
                .WhereIF(request.ReceiveStatus is not null, it => it.ReceiveStatus == request.ReceiveStatus)
                .WhereIF(receiveBegin is not null, it => it.ReceiveTime >= receiveBegin)
                .WhereIF(receiveEnd is not null, it => it.ReceiveTime <= receiveEnd),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc));
    }

    /// <summary>SmsLogServiceImpl#updateSmsSendResult：updateById，null 字段不写。</summary>
    public Task<int> UpdateSendResultAsync(ISqlSugarClient db, long id, bool success, string? apiSendCode, string? apiSendMsg, string? apiRequestId,
        string? apiSerialNo, DateTime now)
    {
        var status = success ? SmsSendStatus.Success : SmsSendStatus.Failure;
        var update = db.UpdateableNoTenant<SmsLogDO>()
            .SetColumns(it => it.SendStatus == status)
            .SetColumns(it => it.SendTime == now);
        if (apiSendCode is not null)
        {
            update = update.SetColumns(it => it.ApiSendCode == apiSendCode);
        }
        if (apiSendMsg is not null)
        {
            update = update.SetColumns(it => it.ApiSendMsg == apiSendMsg);
        }
        if (apiRequestId is not null)
        {
            update = update.SetColumns(it => it.ApiRequestId == apiRequestId);
        }
        if (apiSerialNo is not null)
        {
            update = update.SetColumns(it => it.ApiSerialNo == apiSerialNo);
        }
        return update.UpdateFill(now, null).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    /// <summary>SmsLogServiceImpl#updateSmsReceiveResult：按编号与渠道编码更新，null 字段不写；日志不存在时不报错。</summary>
    public Task<int> UpdateReceiveResultAsync(ISqlSugarClient db, long id, string channelCode, int status, DateTime? receiveTime,
        string? apiReceiveCode, string? apiReceiveMsg, DateTime now)
    {
        var update = db.UpdateableNoTenant<SmsLogDO>().SetColumns(it => it.ReceiveStatus == status);
        if (receiveTime is { } time)
        {
            update = update.SetColumns(it => it.ReceiveTime == time);
        }
        if (apiReceiveCode is not null)
        {
            update = update.SetColumns(it => it.ApiReceiveCode == apiReceiveCode);
        }
        if (apiReceiveMsg is not null)
        {
            update = update.SetColumns(it => it.ApiReceiveMsg == apiReceiveMsg);
        }
        return update.UpdateFill(now, null).Where(it => it.Id == id && it.ChannelCode == channelCode).ExecuteCommandAsync();
    }

    // ---------- 验证码 ----------

    /// <summary>SmsCodeMapper#selectLastByMobile：手机号（与场景）最新的一条，跨租户。</summary>
    public async Task<SmsCodeDO?> SelectLastCodeAsync(ISqlSugarClient db, string mobile, int? scene)
    {
        var rows = await db.QueryableNoTenant<SmsCodeDO>().Where(it => it.Mobile == mobile)
            .WhereIF(scene is not null, it => it.Scene == scene)
            .OrderBy(it => it.Id, OrderByType.Desc).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>按「未使用」条件认领验证码，同时带手机号、场景与签发租户；返回受影响的行数。</summary>
    public Task<int> ClaimCodeAsync(ISqlSugarClient db, long id, long tenantId, string mobile, int scene, string usedIp, DateTime now, long? operatorId) =>
        db.UpdateableNoTenant<SmsCodeDO>()
            .SetColumns(it => it.Used == 1)
            .SetColumns(it => it.UsedTime == now)
            .SetColumns(it => it.UsedIp == usedIp)
            .UpdateFill(now, operatorId)
            .Where(it => it.Id == id && it.Used == 0 && it.TenantId == tenantId && it.Mobile == mobile && it.Scene == scene)
            .ExecuteCommandAsync();

    private static (DateTime? Begin, DateTime? End) Range(DateTime?[]? range) =>
        (range is { Length: > 0 } ? range[0] : null, range is { Length: > 1 } ? range[1] : null);
}
