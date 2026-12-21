using StackExchange.Redis;

namespace Yudao.Framework.Mq;

internal sealed class SenderOptions
{
    public required string Kind { get; init; }
    public required string Address { get; init; }
    public required string Topic { get; init; }
    public required string Group { get; init; }
    public required string Exchange { get; init; }
    public required string Queue { get; init; }

    public static SenderOptions Read(Func<string, string?> env, string domain)
    {
        var prefix = $"YUDAO_{domain.ToUpperInvariant()}_SENDER_";
        var name = "yudao-server-" + domain;
        string? ReadValue(string key) => env(key) is { Length: > 0 } value ? value : null;
        var kind = ReadValue(prefix + "TYPE")?.ToLowerInvariant() ?? "local";
        return new SenderOptions
        {
            Kind = kind,
            Address = kind switch
            {
                "local" or "redis" => "",
                "rabbitmq" => ReadValue("YUDAO_RABBITMQ_URL") ?? "amqp://guest:guest@localhost:5672/%2f",
                "kafka" => ReadValue("YUDAO_KAFKA_BOOTSTRAP_SERVERS") ?? "localhost:9092",
                "rocketmq" => ReadValue("YUDAO_ROCKETMQ_NAME_SERVER") ?? "127.0.0.1:9876",
                _ => throw new FormatException(prefix + "TYPE 应为 local、redis、rabbitmq、kafka 或 rocketmq"),
            },
            Topic = ReadValue(prefix + "TOPIC") ?? name,
            Group = ReadValue(prefix + "CONSUMER_GROUP") ?? name + "-consumer",
            Exchange = ReadValue(prefix + "EXCHANGE") ?? name + "-exchange",
            Queue = ReadValue(prefix + "QUEUE") ?? name + "-queue",
        };
    }
}

internal interface IBroadcast : IAsyncDisposable
{
    Task SubscribeAsync(Func<byte[], string?, Task> receive, CancellationToken cancellationToken);
    Task PublishAsync(byte[] body, Dictionary<string, string> headers);
}

/// <summary>Pub/Sub 复用运行中的 Redis 连接，由 StackExchange.Redis 在断线后恢复订阅。</summary>
internal sealed class RedisBroadcast(IConnectionMultiplexer redis, string channel) : IBroadcast
{
    private readonly RedisChannel _channel = RedisChannel.Literal(channel);
    private ChannelMessageQueue? _queue;

    public async Task SubscribeAsync(Func<byte[], string?, Task> receive, CancellationToken cancellationToken)
    {
        _queue = await redis.GetSubscriber().SubscribeAsync(_channel).ConfigureAwait(false);
        _queue.OnMessage(item => receive((byte[]?)item.Message ?? [], null));
    }

    public Task PublishAsync(byte[] body, Dictionary<string, string> headers) =>
        redis.GetSubscriber().PublishAsync(_channel, body);

    public async ValueTask DisposeAsync()
    {
        if (_queue is not null) await _queue.UnsubscribeAsync().ConfigureAwait(false);
    }
}
