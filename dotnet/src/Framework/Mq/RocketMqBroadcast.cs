using NewLife.RocketMQ;
using NewLife.RocketMQ.Models;
using NewLife.RocketMQ.Protocol;

namespace Yudao.Framework.Mq;

/// <summary>广播消费，每个实例独立获取主题下的全部队列。</summary>
internal sealed class RocketMqBroadcast(SenderOptions options) : IBroadcast
{
    private readonly Producer _producer = new()
    {
        NameServerAddress = options.Address,
        Topic = options.Topic,
        Group = options.Group + "-producer",
        InstanceName = Guid.NewGuid().ToString("N"),
    };
    private readonly Consumer _consumer = new()
    {
        NameServerAddress = options.Address,
        Topic = options.Topic,
        Group = options.Group,
        MessageModel = MessageModels.Broadcasting,
        FromLastOffset = true,
        // SDK 默认只按消费组保存位点，同目录下的不同进程会覆盖彼此的进度。
        OffsetStorePath = Path.Combine(Path.GetTempPath(), $"yudao-rocketmq-{Guid.NewGuid():N}.json"),
        InstanceName = Guid.NewGuid().ToString("N"),
    };

    public async Task SubscribeAsync(Func<byte[], string?, Task> receive, CancellationToken cancellationToken)
    {
        _consumer.OnConsumeAsync = async (_, messages, _) =>
        {
            foreach (var message in messages)
            {
                await receive(message.Body, message.GetUserProperty("tenant-id")).ConfigureAwait(false);
            }
            return true;
        };
        if (!_producer.Start() || !_consumer.Start()) throw new InvalidOperationException("RocketMQ 启动失败");
        // SDK 只在自动均衡发现队列变化时启动消费线程。手动 Rebalance 会先占用分配结果，导致自动调度跳过启动。
        using var startup = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        startup.CancelAfter(TimeSpan.FromSeconds(15));
        while (_consumer.Queues is not { Length: > 0 })
        {
            await Task.Delay(100, startup.Token).ConfigureAwait(false);
        }
    }

    public async Task PublishAsync(byte[] body, Dictionary<string, string> headers)
    {
        var message = new Message { Topic = options.Topic, Body = body };
        foreach (var (key, value) in headers) message.PutUserProperty(key, value);
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(3));
        var result = await _producer.PublishAsync(message, null!, timeout.Token).ConfigureAwait(false);
        if (!IsStored(result.Status)) throw new InvalidOperationException("RocketMQ 发送失败");
    }

    /// <summary>刷盘超时、同步从机超时、没有可用从机时消息已写入 broker，不算失败；Java 不看 syncSend 返回的状态。</summary>
    internal static bool IsStored(SendStatus status) => status != SendStatus.SendError;

    public ValueTask DisposeAsync()
    {
        _consumer.Dispose();
        _producer.Dispose();
        File.Delete(_consumer.OffsetStorePath);
        return ValueTask.CompletedTask;
    }
}
