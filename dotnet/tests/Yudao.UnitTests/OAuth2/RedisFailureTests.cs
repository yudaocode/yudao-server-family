// 合成异常只用于分类与日志文本，旧构造函数缺的 CommandFlags 与被测逻辑无关
#pragma warning disable CS0618

using StackExchange.Redis;
using Xunit;
using Yudao.Module.System.OAuth2;

namespace Yudao.UnitTests.OAuth2;

/// <summary>令牌缓存把连接失败与命令超时都当作 Redis 不可用（独立验收 a82436a 的 P3：Redis 暂停时登录曾按系统异常返回）。</summary>
public class RedisFailureTests
{
    [Fact]
    public void TimeoutCountsAsRedisFailure()
    {
        Assert.True(OAuth2TokenService.IsRedisFailure(new RedisTimeoutException("timeout", CommandStatus.Sent)));
        Assert.True(OAuth2TokenService.IsRedisFailure(new RedisConnectionException(ConnectionFailureType.UnableToConnect, "refused")));
        Assert.True(OAuth2TokenService.IsRedisFailure(new RedisServerException("ERR")));
        Assert.False(OAuth2TokenService.IsRedisFailure(new TimeoutException()));
        Assert.False(OAuth2TokenService.IsRedisFailure(new InvalidOperationException()));
    }

    /// <summary>
    /// StackExchange.Redis 的 <c>ConfigurationOptions.IncludeDetailInExceptions</c> 默认为 true，超时等异常的消息带命令的键
    /// （形如 <c>Timeout performing SET (5000ms), ..., key: oauth2_access_token:{令牌}</c>）。应用日志用的安全文本不含消息原文。
    /// </summary>
    [Fact]
    public void SafeTextDropsRedisKeys()
    {
        const string key = "oauth2_access_token:synthetic-secret-7f3a";
        Assert.True(new ConfigurationOptions().IncludeDetailInExceptions);
        Exception[] errors =
        [
            new RedisTimeoutException($"Timeout performing SET (5000ms), next: SET {key}, inst: 1, qu: 0, key: {key}", CommandStatus.Sent),
            new RedisConnectionException(ConnectionFailureType.SocketFailure, $"SocketFailure on SET {key}"),
            new RedisServerException($"OOM command not allowed, key: {key}"),
        ];
        foreach (var error in errors)
        {
            var text = Yudao.Framework.ApiLog.SafeExceptionText.Of(error);
            Assert.Contains(error.GetType().Name, text, StringComparison.Ordinal);
            Assert.DoesNotContain("synthetic-secret", text, StringComparison.Ordinal);
        }
    }
}
