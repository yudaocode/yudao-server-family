using Yudao.Framework.Common;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Time;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Logger;

/// <summary>
/// 对应 LoginLogCreateReqDTO。Operator 为当前请求的登录用户（写 creator、updater），匿名请求（如登录）为 null。
/// </summary>
internal sealed record LoginLogCreateReq(
    long LogType, long? UserId, int UserType, string Username, int Result, string UserIp, string UserAgent, long? Operator);

/// <summary>
/// 登录日志，对应 Java LoginLogServiceImpl#createLoginLog：立即落库（登录流程不在事务里，后续失败也保留日志，与 Java 一致）。
/// trace_id 为空串：没有接入链路追踪，与 Java 未挂 SkyWalking 时一致。
/// </summary>
internal sealed class LoginLogService(DbFactory dbFactory, AppClock clock)
{
    public async Task CreateLoginLogAsync(TenantScope scope, LoginLogCreateReq req)
    {
        var row = new LoginLogDO
        {
            LogType = req.LogType,
            TraceId = "",
            UserId = req.UserId ?? 0,
            UserType = req.UserType,
            // 按列宽截断，避免超长的账号或 User-Agent 让日志写入失败（见「与 Java 的差异」）
            Username = JavaText.Truncate(req.Username, 50),
            Result = req.Result,
            UserIp = JavaText.Truncate(req.UserIp, 50),
            UserAgent = JavaText.Truncate(req.UserAgent, 512),
            TenantId = scope.InsertId,
        };
        await dbFactory.Create().InsertAsync(row, clock.Now(), req.Operator).ConfigureAwait(false);
    }
}
