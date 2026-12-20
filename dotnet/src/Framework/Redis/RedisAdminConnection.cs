using StackExchange.Redis;

namespace Yudao.Framework.Redis;

/// <summary>
/// 开启管理模式（<c>AllowAdmin</c>）的 Redis 连接，只给 Redis 监控发 INFO、DBSIZE：StackExchange.Redis 把 INFO 算作管理命令，
/// 共用连接不开管理模式（避免其它代码误发 FLUSHDB、CONFIG 一类命令）。与共用连接同一个地址和库号，首次使用时建立；建立失败时
/// 抛出（按系统异常），下次使用再试。
/// </summary>
public sealed class RedisAdminConnection : IDisposable, IAsyncDisposable
{
    private readonly ConfigurationOptions _options;
    private readonly SemaphoreSlim _lock = new(1, 1);
    private IConnectionMultiplexer? _connection;

    public RedisAdminConnection(string url)
    {
        _options = RedisConnections.Parse(url);
        _options.AllowAdmin = true;
    }

    public async Task<IConnectionMultiplexer> GetAsync()
    {
        if (Volatile.Read(ref _connection) is { } existing)
        {
            return existing;
        }
        await _lock.WaitAsync().ConfigureAwait(false);
        try
        {
            if (_connection is null)
            {
                var connection = await ConnectionMultiplexer.ConnectAsync(_options.Clone()).ConfigureAwait(false);
                Volatile.Write(ref _connection, connection);
            }
            return _connection;
        }
        finally
        {
            _lock.Release();
        }
    }

    public void Dispose()
    {
        _connection?.Dispose();
        _lock.Dispose();
    }

    public async ValueTask DisposeAsync()
    {
        if (_connection is not null)
        {
            await _connection.DisposeAsync().ConfigureAwait(false);
        }
        _lock.Dispose();
    }
}
