using System.Reflection;
using Microsoft.Extensions.Logging.Abstractions;
using StackExchange.Redis;
using Xunit;
using Yudao.Framework.Tenant;
using Yudao.Module.System.Enums;
using Yudao.Module.System.Sms;

namespace Yudao.UnitTests.Sms;

/// <summary>短信签发锁的取锁命令已在 Redis 执行而应答丢失：请求失败，只释放自己写入的锁。取锁先于访问数据库，不需要真库。</summary>
public class SmsCodeLockTests
{
    private const string Mobile = "13900000000";

    [Theory]
    [InlineData(null)]
    [InlineData("other")]
    public async Task LostReplyReleasesOnlyItsOwnLock(string? holder)
    {
        var redis = LostReplyLockRedis.Create();
        if (holder is not null)
        {
            redis.Values[SmsCodeService.SendLockKey(Mobile)] = holder;
        }
        var service = new SmsCodeService(null!, null!, null!, redis.Connection, new SmsCodeOptions(), null!, NullLogger<SmsCodeService>.Instance);
        await Assert.ThrowsAsync<RedisTimeoutException>(() =>
            service.SendSmsCodeAsync(TenantScope.Of(1), null, Mobile, SmsScene.TemplateCodes.Keys.First(), "127.0.0.1"));
        Assert.Equal(1, redis.Attempts);
        Assert.Equal(holder, redis.Values.GetValueOrDefault(SmsCodeService.SendLockKey(Mobile)));
    }
}

/// <summary>内存里的 Redis：SET NX 执行后报命令超时，解锁脚本按令牌比较后删除。DispatchProxy 要求可派生的公开类型。</summary>
public class LostReplyLockRedis : DispatchProxy
{
    private LostReplyLockRedis _state = null!;

    public Dictionary<string, string> Values { get; } = new(StringComparer.Ordinal);

    public int Attempts { get; private set; }

    public IConnectionMultiplexer Connection => (IConnectionMultiplexer)(object)this;

    public static LostReplyLockRedis Create()
    {
        var connection = (LostReplyLockRedis)Create<IConnectionMultiplexer, LostReplyLockRedis>();
        connection._state = connection;
        return connection;
    }

    protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
    {
        switch (targetMethod?.Name)
        {
            case nameof(IConnectionMultiplexer.GetDatabase):
                var database = Create<IDatabase, LostReplyLockRedis>();
                ((LostReplyLockRedis)(object)database)._state = _state;
                return database;
            case nameof(IDatabase.StringSetAsync) when args is [RedisKey key, RedisValue value, ..]:
                _state.Attempts++;
                _state.Values.TryAdd(key.ToString(), value.ToString());
#pragma warning disable CS0618 // 合成的超时，旧构造函数缺的 CommandFlags 与被测逻辑无关
                return Task.FromException<bool>(new RedisTimeoutException("Timeout performing SET (5000ms)", CommandStatus.Sent));
#pragma warning restore CS0618
            case nameof(IDatabase.ScriptEvaluateAsync) when args is [string, RedisKey[] { Length: 1 } keys, RedisValue[] { Length: 1 } values, ..]:
                var owned = _state.Values.GetValueOrDefault(keys[0].ToString()) == values[0].ToString();
                if (owned)
                {
                    _state.Values.Remove(keys[0].ToString());
                }
                return Task.FromResult(RedisResult.Create((RedisValue)(owned ? 1 : 0)));
            default:
                throw new NotSupportedException(targetMethod?.Name);
        }
    }
}
