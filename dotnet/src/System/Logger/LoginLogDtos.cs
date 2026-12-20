using Yudao.Framework.Common.Pojo;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Logger;

public sealed class LoginLogPageReqVO : PageParam
{
    public string? UserIp { get; set; }

    public string? Username { get; set; }

    /// <summary>true 只查成功（result = 0），false 只查失败（result &gt; 0），null 不过滤。</summary>
    public bool? Status { get; set; }

    /// <summary>登录时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    public DateTime?[]? CreateTime { get; set; }
}

public sealed class LoginLogRespVO
{
    public long Id { get; init; }

    public long LogType { get; init; }

    public long UserId { get; init; }

    public int UserType { get; init; }

    public string TraceId { get; init; } = "";

    public string Username { get; init; } = "";

    public int Result { get; init; }

    public string UserIp { get; init; } = "";

    public string UserAgent { get; init; } = "";

    public DateTime CreateTime { get; init; }

    internal static LoginLogRespVO Of(LoginLogDO row) => new()
    {
        Id = row.Id,
        LogType = row.LogType,
        UserId = row.UserId,
        UserType = row.UserType,
        TraceId = row.TraceId,
        Username = row.Username,
        Result = row.Result,
        UserIp = row.UserIp,
        UserAgent = row.UserAgent,
        CreateTime = row.CreateTime,
    };
}
