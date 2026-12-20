using StackExchange.Redis;

namespace Yudao.Framework.Redis;

/// <summary>
/// Redis 故障的统一判定：连接与服务端错误（<see cref="RedisException"/> 及其子类）和命令超时。<see cref="RedisTimeoutException"/> 继承
/// <see cref="TimeoutException"/>，不是 RedisException，只捕获 RedisException 时命令超时会漏过。
/// </summary>
public static class RedisFailures
{
    public static bool IsRedisFailure(Exception exception) => exception is RedisException or RedisTimeoutException;
}
