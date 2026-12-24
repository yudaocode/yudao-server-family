using System.Globalization;
using System.Security.Cryptography;
using Microsoft.Extensions.Logging;
using SqlSugar;
using StackExchange.Redis;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Redis;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Sms;

/// <summary>
/// yudao.sms-code.*（SmsCodeProperties）。默认值同 Java application.yaml 与 SmsCodeProperties；验证码范围默认 6 位随机数（Java 的
/// application.yaml 为方便测试固定成 9999，见 dotnet/AGENTS.md 第 13 节），可由 YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END 修改。
/// </summary>
public sealed record SmsCodeOptions
{
    /// <summary>验证码上限：system_sms_code.code 在 MySQL 与 PostgreSQL 都是 varchar(6)。</summary>
    public const int MaxEndCode = 999_999;

    public TimeSpan ExpireTimes { get; init; } = TimeSpan.FromMinutes(10);

    public TimeSpan SendFrequency { get; init; } = TimeSpan.FromMinutes(1);

    public int SendMaximumPerDay { get; init; } = 10;

    public int SendMaximumPerIpPerDay { get; init; } = 20;

    public int SendMaximumPerIpPerHour { get; init; } = 10;

    public int ValidateMaximumQuantity { get; init; } = 5;

    public int BeginCode { get; init; } = 100_000;

    public int EndCode { get; init; } = MaxEndCode;

    /// <summary>
    /// 验证码范围能否生成并写入：0 ≤ BeginCode ≤ EndCode ≤ <see cref="MaxEndCode"/>（Java 不校验，begin 大于 end 时发送报
    /// IllegalArgumentException，超过 6 位时写库失败）。
    /// </summary>
    public void Validate()
    {
        if (BeginCode < 0 || EndCode < 0)
        {
            throw new InvalidOperationException("验证码范围不能为负数");
        }
        if (BeginCode > EndCode)
        {
            throw new InvalidOperationException("验证码范围的起始值不能大于结束值");
        }
        if (EndCode > MaxEndCode)
        {
            throw new InvalidOperationException($"验证码范围的结束值不能超过 {MaxEndCode}（验证码列宽 6）");
        }
    }
}

/// <summary>
/// 短信验证码，对应 Java SmsCodeServiceImpl 与 SmsCodeRedisDAO。验证码绑定签发时的请求租户（Java @TenantIgnore 不写 tenant_id），同一手机号的
/// 签发经 Redis 锁与数据库命名锁串行（Java 并发签发时发送间隔与当日条数都会通过），见 dotnet/AGENTS.md 第 13 节。
/// </summary>
internal sealed partial class SmsCodeService(
    DbFactory dbFactory,
    SmsRepository repository,
    SmsService smsService,
    IConnectionMultiplexer redis,
    SmsCodeOptions options,
    AppClock clock,
    ILogger<SmsCodeService> logger)
{
    /// <summary>Redis 签发锁的有效期：远小于发送间隔（默认 1 分钟），进程中途退出时最多影响这段时间。互斥的正确性由数据库命名锁保证，不依赖它。</summary>
    private static readonly TimeSpan SendLockTtl = TimeSpan.FromSeconds(10);

    /// <summary>SmsCodeRedisDAO 的额度预占脚本（原样）。</summary>
    private const string ReserveScript = "local count = redis.call('INCR', KEYS[1])\n"
                                         + "if count == 1 then\n"
                                         + "    redis.call('EXPIRE', KEYS[1], ARGV[2])\n"
                                         + "end\n"
                                         + "if count > tonumber(ARGV[1]) then\n"
                                         + "    redis.call('DECR', KEYS[1])\n"
                                         + "    return 0\n"
                                         + "end\n"
                                         + "return 1\n";

    /// <summary>SmsCodeRedisDAO 的额度归还脚本（原样）。</summary>
    private const string ReleaseScript = "if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then\n"
                                         + "    return redis.call('DECR', KEYS[1])\n"
                                         + "end\n"
                                         + "return 0\n";

    /// <summary>只删除自己持有的签发锁。</summary>
    private const string UnlockScript = "if redis.call('GET', KEYS[1]) == ARGV[1] then\n"
                                        + "    return redis.call('DEL', KEYS[1])\n"
                                        + "end\n"
                                        + "return 0\n";

    /// <summary>
    /// SmsCodeServiceImpl#sendSmsCode：创建验证码记录后按场景的模板发送（参数 code，短信日志里遮蔽）。不在事务里：发送失败时验证码记录与 IP
    /// 额度保留（同 Java）。验证码绑定 scope 的租户。
    /// </summary>
    public async Task SendSmsCodeAsync(TenantScope scope, long? operatorId, string mobile, int scene, string ip)
    {
        if (!SmsScene.TemplateCodes.TryGetValue(scene, out var templateCode))
        {
            throw new InvalidOperationException($"验证码场景({scene}) 查找不到配置");
        }
        var tenantId = CodeTenantId(scope);
        var code = await CreateSmsCodeAsync(operatorId, tenantId, mobile, scene, ip).ConfigureAwait(false);
        var parameters = JsonValue.ParseFirst("{\"code\":" + JsonText.Quote(code) + "}");
        await smsService.SendSingleSmsAsync(operatorId, mobile, null, null, templateCode, parameters, SmsTemplateParams.CodeParam)
            .ConfigureAwait(false);
    }

    /// <summary>
    /// SmsCodeServiceImpl#createSmsCode：发送间隔按手机号 + 场景，当日条数按手机号（都跨租户，不因租户绑定放宽），再依次占用 IP 当日与当前小时的
    /// 额度（小时额度不足时归还当日额度）。同一手机号的签发串行，两道锁：
    /// <list type="number">
    /// <item>Redis 锁 <c>sms_code_send_lock:{手机号}</c>（10 秒）先挡住同一手机号的并发请求，不为它们占数据库连接；</item>
    /// <item>「读最新记录 → 判断间隔与条数 → 写入」整段再持有同名的数据库会话锁（<see cref="DbNamedLock"/>），它不按时间过期：库端排队或慢查询
    /// 超过 Redis 租期、后来者拿到 Redis 锁时，取不到数据库锁同样报发送过快，不会两人都按同一条旧记录签发。写入在释放数据库锁之前已提交。</item>
    /// </list>
    /// </summary>
    private async Task<string> CreateSmsCodeAsync(long? operatorId, long tenantId, string mobile, int scene, string ip)
    {
        var database = redis.GetDatabase();
        var lockKey = SendLockKey(mobile);
        var token = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));
        try
        {
            // 命令超时或断开时锁可能已经写入，所以取锁也在 try 里；没有取到时按令牌释放不影响持有者
            if (!await database.StringSetAsync(lockKey, token, SendLockTtl, When.NotExists).ConfigureAwait(false))
            {
                throw ServiceException.Of(ErrorCodeConstants.SmsCodeSendTooFast);
            }
            return await DbNamedLock.InLockedTransactionAsync(dbFactory, lockKey, SendLockRow,
                db => CreateSmsCodeLockedAsync(db, database, operatorId, tenantId, mobile, scene, ip),
                () => ServiceException.Of(ErrorCodeConstants.SmsCodeSendTooFast)).ConfigureAwait(false);
        }
        finally
        {
            await ReleaseSendLockAsync(database, lockKey, token).ConfigureAwait(false);
        }
    }

    internal static readonly DbLockRow SendLockRow = new("system_sms_code", "mobile", "code", "create_ip", "scene", "today_index", "used");

    /// <summary>同一手机号的签发锁名（Redis 键与数据库命名锁同名）。</summary>
    internal static string SendLockKey(string mobile) => "sms_code_send_lock:" + mobile;

    /// <summary>
    /// 释放 Redis 签发锁（只删自己持有的）。这一步在验证码已经写入之后：Redis 故障（含命令超时 <see cref="RedisTimeoutException"/>，它不是
    /// RedisException）只记警告、不抛出，调用方照常发送；没删掉的锁 10 秒后自然过期。
    /// </summary>
    private async Task ReleaseSendLockAsync(IDatabase database, string lockKey, string token)
    {
        try
        {
            await database.ScriptEvaluateAsync(UnlockScript, [(RedisKey)lockKey], [(RedisValue)token]).ConfigureAwait(false);
        }
        catch (Exception exception) when (RedisFailures.IsRedisFailure(exception))
        {
            LogUnlockFailed(logger, exception.GetType().Name);
        }
    }

    /// <summary>持有两道签发锁时的判断与写入：读最新记录与插入都用持锁事务的句柄 db。</summary>
    private async Task<string> CreateSmsCodeLockedAsync(ISqlSugarClient db, IDatabase database, long? operatorId, long tenantId, string mobile,
        int scene, string ip)
    {
        var last = await repository.SelectLastCodeAsync(db, mobile, null).ConfigureAwait(false);
        var lastScene = last;
        if (last is not null && last.Scene != scene)
        {
            lastScene = await repository.SelectLastCodeAsync(db, mobile, scene).ConfigureAwait(false);
        }
        var now = clock.Now();
        if (lastScene is not null && now - lastScene.CreateTime < options.SendFrequency)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsCodeSendTooFast);
        }
        var lastToday = last is not null && last.CreateTime.Date == now.Date;
        if (lastToday && last!.TodayIndex >= options.SendMaximumPerDay)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsCodeExceedSendMaximumQuantityPerDay);
        }
        var dayKey = "sms_code_send_ip_count:" + now.ToString("yyyyMMdd", CultureInfo.InvariantCulture) + ":" + ip;
        if (!await TryReserveAsync(database, dayKey, options.SendMaximumPerIpPerDay, TimeSpan.FromHours(24)).ConfigureAwait(false))
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsCodeExceedSendMaximumQuantityPerIpDay);
        }
        var hourKey = "sms_code_send_ip_hour_count:" + now.ToString("yyyyMMddHH", CultureInfo.InvariantCulture) + ":" + ip;
        if (!await TryReserveAsync(database, hourKey, options.SendMaximumPerIpPerHour, TimeSpan.FromHours(1)).ConfigureAwait(false))
        {
            await ReleaseAsync(database, dayKey).ConfigureAwait(false);
            throw ServiceException.Of(ErrorCodeConstants.SmsCodeExceedSendMaximumQuantityPerIpHour);
        }
        // String.format("%0" + endCode 的位数 + "d", randomInt(beginCode, endCode + 1))
        var width = options.EndCode.ToString(CultureInfo.InvariantCulture).Length;
        var code = RandomNumberGenerator.GetInt32(options.BeginCode, options.EndCode + 1).ToString("D" + width.ToString(CultureInfo.InvariantCulture),
            CultureInfo.InvariantCulture);
        var row = new SmsCodeDO
        {
            Mobile = mobile,
            Code = code,
            Scene = scene,
            TodayIndex = lastToday ? last!.TodayIndex + 1 : 1,
            CreateIp = ip,
            Used = 0,
            TenantId = tenantId,
        };
        await db.InsertAsync(row, now, operatorId).ConfigureAwait(false);
        return code;
    }

    /// <summary>
    /// SmsCodeServiceImpl#useSmsCode：校验后按「未使用」条件认领，并发认领时只有一个成功、其余报已使用。tx 为调用方的事务（Java 找回密码的
    /// @Transactional），null 时直接执行。认领条件同时带手机号、场景与签发租户，校验与认领之间行的身份不变。
    /// </summary>
    public async Task UseSmsCodeAsync(ISqlSugarClient? tx, TenantScope scope, long? operatorId, string mobile, string code, int scene, string usedIp)
    {
        var db = tx ?? dbFactory.Create();
        var tenantId = CodeTenantId(scope);
        var last = await ValidateSmsCodeAsync(db, tenantId, mobile, code, scene).ConfigureAwait(false);
        var updated = await repository.ClaimCodeAsync(db, last.Id, tenantId, mobile, scene, usedIp, clock.Now(), operatorId).ConfigureAwait(false);
        if (updated == 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsCodeUsed);
        }
    }

    /// <summary>
    /// SmsCodeServiceImpl#validateSmsCode0：只认该手机号与场景最新的一条（跨租户取，新签发的使其它租户之前的失效，同 Java）；签发租户不一致时报
    /// 不存在，先于过期、已使用与错误次数，租户为 0 的旧行（Java 写入）在任何租户都不通过；再先过期、已使用，然后预占一次校验次数（达到上限报
    /// 1_002_014_006），验证码不对时保留这次次数、对时归还。
    /// </summary>
    private async Task<SmsCodeDO> ValidateSmsCodeAsync(ISqlSugarClient db, long tenantId, string mobile, string code, int scene)
    {
        var last = await repository.SelectLastCodeAsync(db, mobile, scene).ConfigureAwait(false);
        if (last is null || last.TenantId != tenantId)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsCodeNotFound);
        }
        if (clock.Now() - last.CreateTime >= options.ExpireTimes)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsCodeExpired);
        }
        if (last.Used == 1)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsCodeUsed);
        }
        var database = redis.GetDatabase();
        var key = "sms_code_validate_count:" + last.Id.ToString(CultureInfo.InvariantCulture);
        if (!await TryReserveAsync(database, key, options.ValidateMaximumQuantity, options.ExpireTimes).ConfigureAwait(false))
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsCodeExceedValidateMaximumQuantity);
        }
        if (last.Code != code)
        {
            throw ServiceException.Of(ErrorCodeConstants.SmsCodeNotFound);
        }
        await ReleaseAsync(database, key).ConfigureAwait(false);
        return last;
    }

    /// <summary>验证码绑定的租户：须为真实租户（编号大于 0）。忽略租户的上下文没有可绑定的租户，按系统异常拒绝。</summary>
    private static long CodeTenantId(TenantScope scope) =>
        scope.IdOrNull is { } id && id > 0 ? id : throw new InvalidOperationException("短信验证码需要真实租户");

    private static async Task<bool> TryReserveAsync(IDatabase database, string key, int limit, TimeSpan timeout)
    {
        var result = await database.ScriptEvaluateAsync(ReserveScript, [(RedisKey)key],
            [(RedisValue)limit.ToString(CultureInfo.InvariantCulture), (RedisValue)((long)timeout.TotalSeconds).ToString(CultureInfo.InvariantCulture)])
            .ConfigureAwait(false);
        return (long)result == 1;
    }

    private static Task<RedisResult> ReleaseAsync(IDatabase database, string key) => database.ScriptEvaluateAsync(ReleaseScript, [(RedisKey)key]);

    [LoggerMessage(Level = LogLevel.Warning, Message = "[createSmsCode][释放签发锁失败] error={Error}")]
    private static partial void LogUnlockFailed(ILogger logger, string error);
}
