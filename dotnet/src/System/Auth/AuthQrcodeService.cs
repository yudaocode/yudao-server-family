using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using StackExchange.Redis;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Auth;

/// <summary>
/// 管理后台扫码登录二维码，对应 Java AdminAuthQrcodeServiceImpl 与 AdminAuthQrcodeRedisDAO：一个 Hash（<c>auth_qrcode:{id}:{tenantId}</c>，
/// 180 秒）保存 status、secretHash（领取凭证的 SHA-256 小写十六进制）与 userId，创建、确认、领取各用同一段 Lua 脚本保证原子性。
/// </summary>
internal sealed class AuthQrcodeService(IConnectionMultiplexer redis)
{
    /// <summary>手机端识别登录二维码的前缀，不包含电脑领取凭证。</summary>
    internal const string QrcodePrefix = "YuDaoLogin:";

    internal static readonly TimeSpan ExpireTime = TimeSpan.FromSeconds(180);

    internal const int StatusWaiting = 0;

    internal const int StatusConfirmed = 1;

    /// <summary>创建等待确认的二维码并原子设置过期时间；已有编号不覆盖。</summary>
    private const string CreateScript = """
        if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
        redis.call('HSET', KEYS[1], 'status', ARGV[1], 'secretHash', ARGV[2])
        redis.call('EXPIRE', KEYS[1], ARGV[3])
        return 1
        """;

    /// <summary>等待确认时绑定用户；同一用户重复确认直接返回，其他用户不能覆盖；不刷新 TTL。</summary>
    private const string ConfirmScript = """
        local status = redis.call('HGET', KEYS[1], 'status')
        if not status then return nil end
        if status == ARGV[3] then return redis.call('HGET', KEYS[1], 'userId') end
        if status ~= ARGV[2] then return nil end
        redis.call('HSET', KEYS[1], 'userId', ARGV[1], 'status', ARGV[3])
        return ARGV[1]
        """;

    /// <summary>校验领取凭证，返回状态和用户；已确认时原子删除，保证只能领取一次。</summary>
    private const string PollScript = """
        if redis.call('HGET', KEYS[1], 'secretHash') ~= ARGV[1] then return {} end
        local status = redis.call('HGET', KEYS[1], 'status')
        if status == ARGV[2] then return {status} end
        if status ~= ARGV[3] then return {} end
        local userId = redis.call('HGET', KEYS[1], 'userId')
        if not userId then return {} end
        redis.call('DEL', KEYS[1])
        return {status, userId}
        """;

    private static readonly RedisValue Waiting = StatusWaiting.ToString(CultureInfo.InvariantCulture);

    private static readonly RedisValue Confirmed = StatusConfirmed.ToString(CultureInfo.InvariantCulture);

    /// <summary>AdminAuthQrcodeServiceImpl#createAuthQrcode：编号与凭证都是 hutool simpleUUID（32 位小写十六进制）。</summary>
    public async Task<AuthQrcodeCreateRespVO> CreateAsync(TenantScope scope)
    {
        var qrcodeId = Guid.NewGuid().ToString("N");
        var secret = Guid.NewGuid().ToString("N");
        var created = await redis.GetDatabase().ScriptEvaluateAsync(CreateScript, [FormatKey(scope, qrcodeId)],
            [Waiting, Sha256Hex(secret), (long)ExpireTime.TotalSeconds]).ConfigureAwait(false);
        if ((long)created != 1)
        {
            throw ServiceException.Of(ErrorCodeConstants.AuthQrcodeInvalid);
        }
        return new AuthQrcodeCreateRespVO
        {
            QrcodeId = qrcodeId,
            Secret = secret,
            QrContent = QrcodePrefix + qrcodeId,
            ExpiresIn = (int)ExpireTime.TotalSeconds,
        };
    }

    /// <summary>AdminAuthQrcodeRedisDAO#confirm：过期或已领取报 1_002_000_009，已被其他用户确认报 1_002_000_010。</summary>
    public async Task ConfirmAsync(TenantScope scope, string qrcodeId, long userId)
    {
        var user = userId.ToString(CultureInfo.InvariantCulture);
        var result = await redis.GetDatabase().ScriptEvaluateAsync(ConfirmScript, [FormatKey(scope, qrcodeId)],
            [user, Waiting, Confirmed]).ConfigureAwait(false);
        if (result.IsNull)
        {
            throw ServiceException.Of(ErrorCodeConstants.AuthQrcodeInvalid);
        }
        if ((string?)result != user)
        {
            throw ServiceException.Of(ErrorCodeConstants.AuthQrcodeAlreadyConfirmed);
        }
    }

    /// <summary>
    /// AdminAuthQrcodeRedisDAO#poll：过期、已领取或凭证不正确报 1_002_000_009；等待确认时返回 (0, null)；已确认时删除二维码并返回 (1, 用户编号)。
    /// </summary>
    public async Task<(int Status, long? UserId)> PollAsync(TenantScope scope, string qrcodeId, string secret)
    {
        var result = await redis.GetDatabase().ScriptEvaluateAsync(PollScript, [FormatKey(scope, qrcodeId)],
            [Sha256Hex(secret), Waiting, Confirmed]).ConfigureAwait(false);
        var items = result.IsNull ? [] : (RedisResult[])result!;
        if (items.Length == 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.AuthQrcodeInvalid);
        }
        if ((string?)items[0] == (string?)Waiting)
        {
            return (StatusWaiting, null);
        }
        return (StatusConfirmed, long.Parse((string)items[1]!, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture));
    }

    /// <summary>与项目租户缓存一致，带租户后缀隔离；忽略租户时沿用普通 key。</summary>
    internal static RedisKey FormatKey(TenantScope scope, string qrcodeId) =>
        scope.IdOrNull is { } tenantId
            ? "auth_qrcode:" + qrcodeId + ":" + tenantId.ToString(CultureInfo.InvariantCulture)
            : "auth_qrcode:" + qrcodeId;

    /// <summary>hutool DigestUtil#sha256Hex：UTF-8 字节的 SHA-256，小写十六进制。</summary>
    internal static string Sha256Hex(string text) => Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(text)));
}
