using System.Collections.Concurrent;
using System.Globalization;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.ExceptionServices;
using System.Security.Cryptography;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using MySqlConnector;
using StackExchange.Redis;
using Xunit;
using Yudao.Framework.Common;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Enums;
using Yudao.Module.System.Sms;

namespace Yudao.IntegrationTests;

/// <summary>
/// 验证码签发的两道锁（Redis 租约与数据库命名锁）与提交后的发送：在真库上直接调用 <see cref="SmsCodeService"/>。场景用种子模板
/// admin-sms-login（渠道 4，钉钉调试）；用例期间把渠道 4 关闭，发送只写 IGNORE 日志、不访问外部渠道，结束后恢复。
/// </summary>
public sealed class SmsCodeIssueTests(ServerFixture fixture)
{
    private const int AdminSmsLoginScene = 21;
    private const long DebugChannelId = 4;

    private static CancellationToken Ct => Http.Ct;

    private sealed class CapturingLogger : ILogger<SmsCodeService>
    {
        public ConcurrentQueue<(LogLevel Level, string Message)> Entries { get; } = new();

        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;

        public bool IsEnabled(LogLevel logLevel) => true;

        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter) =>
            Entries.Enqueue((logLevel, formatter(state, exception)));
    }

    [Fact]
    public async Task IssueReleasesBothLocksAndSends()
    {
        var mobile = NewMobile();
        var logger = new CapturingLogger();
        await WithDebugChannelDisabledAsync(() =>
            NewService(fixture.Redis, logger).SendSmsCodeAsync(TenantScope.Of(1), null, mobile, AdminSmsLoginScene, NewIp()));

        Assert.Equal(1, await CodeCountAsync(mobile));
        Assert.Equal(1, await IgnoredLogCountAsync(mobile));
        Assert.False(await fixture.Redis.GetDatabase().KeyExistsAsync(SmsCodeService.SendLockKey(mobile)));
        Assert.False(await DbLockHeldAsync(mobile));
        Assert.Empty(logger.Entries);
    }

    /// <summary>验证码写入后解锁遇到 Redis 命令超时（RedisTimeoutException 不是 RedisException）：只记警告，照常发送，Redis 锁留给 TTL 收回。</summary>
    [Fact]
    public async Task UnlockTimeoutAfterCommitStillSends()
    {
        var mobile = NewMobile();
        var logger = new CapturingLogger();
        var unlocks = new StrongBox<int>();
        var lockKey = SmsCodeService.SendLockKey(mobile);
        try
        {
            await WithDebugChannelDisabledAsync(() => NewService(FailingUnlockRedis.Wrap(fixture.Redis, unlocks), logger)
                .SendSmsCodeAsync(TenantScope.Of(1), null, mobile, AdminSmsLoginScene, NewIp()));

            Assert.Equal(1, unlocks.Value);
            Assert.Equal(1, await CodeCountAsync(mobile));
            Assert.Equal(1, await IgnoredLogCountAsync(mobile));
            var entry = Assert.Single(logger.Entries);
            Assert.Equal(LogLevel.Warning, entry.Level);
            Assert.Equal("[createSmsCode][释放签发锁失败] error=" + nameof(RedisTimeoutException), entry.Message);
            var ttl = await fixture.Redis.GetDatabase().KeyTimeToLiveAsync(lockKey);
            Assert.True(ttl is { } left && left > TimeSpan.Zero && left <= TimeSpan.FromSeconds(10), ttl?.ToString());
            Assert.False(await DbLockHeldAsync(mobile));
        }
        finally
        {
            await fixture.Redis.GetDatabase().KeyDeleteAsync(lockKey);
        }
    }

    /// <summary>
    /// 先到的签发持有数据库锁后卡在库里（另一会话 LOCK TABLES 挡住读最新记录），期间 Redis 租约失效（删键模拟过期）；后到的签发拿到 Redis 锁，
    /// 但取不到数据库锁，立即报发送过快、不等库。放开后先到的照常写入并发送：只签发一条。只靠 Redis 租约时后到的会排在同一张表上，放开后两人都按
    /// 「没有旧记录」各写一条。
    /// </summary>
    [Fact]
    public async Task SlowIssueBeyondRedisLeaseIssuesOnce()
    {
        var mobile = NewMobile();
        var service = NewService(fixture.Redis, new CapturingLogger());
        await WithDebugChannelDisabledAsync(async () =>
        {
            var blocker = (MySqlConnection)fixture.Db.CreateConnection();
            await using (blocker)
            {
                await blocker.OpenAsync(Ct);
                await ExecuteAsync(blocker, "LOCK TABLES system_sms_code WRITE");
                Task first;
                Task second;
                bool secondDoneBeforeUnlock;
                try
                {
                    first = Task.Run(() => service.SendSmsCodeAsync(TenantScope.Of(1), null, mobile, AdminSmsLoginScene, NewIp()), Ct);
                    await WaitUntilAsync(() => DbLockHeldAsync(mobile), first);
                    await fixture.Redis.GetDatabase().KeyDeleteAsync(SmsCodeService.SendLockKey(mobile));
                    second = Task.Run(() => service.SendSmsCodeAsync(TenantScope.Of(1), null, mobile, AdminSmsLoginScene, NewIp()), Ct);
                    await Task.WhenAny(second, Task.Delay(TimeSpan.FromSeconds(15), Ct));
                    secondDoneBeforeUnlock = second.IsCompleted;
                    Assert.False(first.IsCompleted);
                }
                finally
                {
                    await ExecuteAsync(blocker, "UNLOCK TABLES");
                }
#pragma warning disable VSTHRD003 // first、second 是本测试用 Task.Run 启动的签发，不涉及同步上下文
                await first;
                var error = await Assert.ThrowsAsync<ServiceException>(() => second);
#pragma warning restore VSTHRD003
                Assert.True(secondDoneBeforeUnlock);
                Assert.Equal(ErrorCodeConstants.SmsCodeSendTooFast.Code, error.Code);
            }
        });

        Assert.Equal(1, await CodeCountAsync(mobile));
        Assert.Equal(1, await IgnoredLogCountAsync(mobile));
        Assert.False(await DbLockHeldAsync(mobile));
    }

    private SmsCodeService NewService(IConnectionMultiplexer redis, ILogger<SmsCodeService> logger) => new(
        fixture.Db, fixture.Services.GetRequiredService<SmsRepository>(), fixture.Services.GetRequiredService<SmsService>(), redis,
        new SmsCodeOptions(), fixture.Clock, logger);

    private async Task WithDebugChannelDisabledAsync(Func<Task> work)
    {
        var db = fixture.Db.Create();
        await db.Ado.ExecuteCommandAsync("UPDATE system_sms_channel SET status = 1 WHERE id = @id", new { id = DebugChannelId });
        try
        {
            await work();
        }
        finally
        {
            await db.Ado.ExecuteCommandAsync("UPDATE system_sms_channel SET status = 0 WHERE id = @id", new { id = DebugChannelId });
        }
    }

    private Task<int> CodeCountAsync(string mobile) =>
        fixture.Db.Create().Ado.GetIntAsync("SELECT COUNT(*) FROM system_sms_code WHERE mobile = @mobile", new { mobile });

    private Task<int> IgnoredLogCountAsync(string mobile) =>
        fixture.Db.Create().Ado.GetIntAsync(
            "SELECT COUNT(*) FROM system_sms_log WHERE mobile = @mobile AND template_code = 'admin-sms-login' AND send_status = @status",
            new { mobile, status = SmsStatus.SendIgnore });

    /// <summary>该手机号的数据库签发锁是否被某个会话持有（MySQL IS_USED_LOCK）。</summary>
    private async Task<bool> DbLockHeldAsync(string mobile)
    {
        var holder = await fixture.Db.Create().Ado.GetScalarAsync("SELECT IS_USED_LOCK(@name)", new { name = SmsCodeService.SendLockKey(mobile) });
        return holder is not null and not DBNull;
    }

    private static async Task WaitUntilAsync(Func<Task<bool>> condition, Task running)
    {
        var deadline = DateTime.UtcNow.AddSeconds(30);
        while (!await condition())
        {
            if (running.IsCompleted)
            {
#pragma warning disable VSTHRD003 // running 是调用方用 Task.Run 启动的签发，结束了就取出它的异常
                await running;
#pragma warning restore VSTHRD003
                Assert.Fail("签发在取得数据库锁之前就结束了");
            }
            Assert.True(DateTime.UtcNow < deadline, "等待签发取得数据库锁超时");
            await Task.Delay(50, Ct);
        }
    }

    private static async Task ExecuteAsync(MySqlConnection connection, string sql)
    {
        var command = new MySqlCommand(sql, connection);
        await using (command)
        {
            await command.ExecuteNonQueryAsync(Ct);
        }
    }

    private static string NewMobile() => "139" + RandomNumberGenerator.GetInt32(0, 100_000_000).ToString("D8", CultureInfo.InvariantCulture);

    private static string NewIp() =>
        string.Join('.', 10, RandomNumberGenerator.GetInt32(0, 256), RandomNumberGenerator.GetInt32(0, 256), RandomNumberGenerator.GetInt32(1, 255));
}

/// <summary>
/// 转发到真实 Redis 的代理：只有签发锁的解锁脚本（DEL <c>sms_code_send_lock:*</c>）以命令超时失败，计数放在 unlocks。
/// DispatchProxy 要求可派生的公开类型。
/// </summary>
public class FailingUnlockRedis : DispatchProxy
{
    private object _target = null!;
    private StrongBox<int> _unlocks = null!;

    public static IConnectionMultiplexer Wrap(IConnectionMultiplexer target, StrongBox<int> unlocks) =>
        Proxy<IConnectionMultiplexer>(target, unlocks);

    protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
    {
        ArgumentNullException.ThrowIfNull(targetMethod);
        if (_target is IConnectionMultiplexer && targetMethod.Name == nameof(IConnectionMultiplexer.GetDatabase))
        {
            return Proxy((IDatabase)Forward(targetMethod, args)!, _unlocks);
        }
        if (_target is IDatabase && targetMethod.Name == nameof(IDatabase.ScriptEvaluateAsync) && args is [string script, RedisKey[] keys, ..]
            && script.Contains("redis.call('DEL'", StringComparison.Ordinal) && keys.Length == 1
            && keys[0].ToString().StartsWith("sms_code_send_lock:", StringComparison.Ordinal))
        {
            Interlocked.Increment(ref _unlocks.Value);
#pragma warning disable CS0618 // 合成的超时只用于触发解锁失败分支，旧构造函数缺的 CommandFlags 与被测逻辑无关
            return Task.FromException<RedisResult>(new RedisTimeoutException("Timeout performing EVAL (5000ms)", CommandStatus.Sent));
#pragma warning restore CS0618
        }
        return Forward(targetMethod, args);
    }

    private static T Proxy<T>(T target, StrongBox<int> unlocks) where T : class
    {
        var proxy = Create<T, FailingUnlockRedis>();
        var self = (FailingUnlockRedis)(object)proxy;
        self._target = target;
        self._unlocks = unlocks;
        return proxy;
    }

    private object? Forward(MethodInfo targetMethod, object?[]? args)
    {
        try
        {
            return targetMethod.Invoke(_target, args);
        }
        catch (TargetInvocationException exception) when (exception.InnerException is not null)
        {
            ExceptionDispatchInfo.Throw(exception.InnerException);
            throw;
        }
    }
}
