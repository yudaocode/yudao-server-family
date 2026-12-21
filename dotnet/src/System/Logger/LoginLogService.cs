using SqlSugar;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Logger;

/// <summary>
/// 对应 LoginLogCreateReqDTO。Operator 为当前请求的登录用户（写 creator、updater），匿名请求（如登录）为 null。
/// </summary>
internal sealed record LoginLogCreateReq(
    long LogType, long? UserId, int UserType, string Username, int Result, string UserIp, string UserAgent, long? Operator);

/// <summary>
/// 登录日志查询，对应 Java LoginLogServiceImpl#getLoginLog、#getLoginLogPage 与 LoginLogMapper#selectPage。
/// </summary>
public interface ILoginLogService
{
    Task<LoginLogRespVO?> GetLoginLogAsync(TenantScope tenant, long id);

    Task<PageResult<LoginLogRespVO>> GetLoginLogPageAsync(TenantScope tenant, LoginLogPageReqVO request);
}

/// <summary>
/// 登录日志，对应 Java LoginLogServiceImpl#createLoginLog：立即落库（登录流程不在事务里，后续失败也保留日志，与 Java 一致）。
/// trace_id 为空串：没有接入链路追踪，与 Java 未挂 SkyWalking 时一致。
/// 表不在 @TenantIgnore 里（LoginLogDO 继承 BaseDO，但 TenantDatabaseInterceptor 只按注解忽略），读写都按租户。
/// </summary>
internal sealed class LoginLogService(DbFactory dbFactory, AppClock clock) : ILoginLogService
{
    public async Task<LoginLogRespVO?> GetLoginLogAsync(TenantScope tenant, long id)
    {
        var rows = await dbFactory.Create().TenantQueryable<LoginLogDO>(tenant).Where(it => it.Id == id).Take(1).ToListAsync()
            .ConfigureAwait(false);
        return rows.Count == 0 ? null : LoginLogRespVO.Of(rows[0]);
    }

    public async Task<PageResult<LoginLogRespVO>> GetLoginLogPageAsync(TenantScope tenant, LoginLogPageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        // LoginResultEnum.SUCCESS = 0：status=true 查成功，false 查 result > 0 的各种失败
        var page = await PageQueries.SelectPageAsync(
            () => db.TenantQueryable<LoginLogDO>(tenant)
                .WhereIF(StringUtils.HasText(request.UserIp), it => it.UserIp.Contains(request.UserIp!))
                .WhereIF(StringUtils.HasText(request.Username), it => it.Username.Contains(request.Username!))
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end)
                .WhereIF(request.Status == true, it => it.Result == 0)
                .WhereIF(request.Status == false, it => it.Result > 0),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(LoginLogRespVO.Of);
    }

    public async Task CreateLoginLogAsync(TenantScope scope, LoginLogCreateReq req)
    {
        var row = new LoginLogDO
        {
            LogType = req.LogType,
            TraceId = "",
            UserId = req.UserId ?? 0,
            UserType = req.UserType,
            // 原样写入：超出列宽（账号 50、IP 50、User-Agent 512）时写库失败按系统异常，登录不签发令牌（Java 9be291b8 双库实跑）
            Username = req.Username,
            Result = req.Result,
            UserIp = req.UserIp,
            UserAgent = req.UserAgent,
            TenantId = scope.InsertId,
        };
        // 匿名登录的 creator、updater 写 SQL NULL（Java 9be291b8 双库实跑，e2e test_login_audit_fields_and_ip_width）
        await dbFactory.Create().InsertWithNullAuditAsync(row, clock.Now(), req.Operator).ConfigureAwait(false);
    }
}
