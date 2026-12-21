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
        await _consumer.Rebalance().WaitAsync(cancellationToken).ConfigureAwait(false);
        if (_consumer.Queues is not { Length: > 0 }) throw new InvalidOperationException("RocketMQ 未分配消费队列");
    }

    public async Task PublishAsync(byte[] body, Dictionary<string, string> headers)
    {
        var message = new Message { Topic = options.Topic, Body = body };
        foreach (var (key, value) in headers) message.PutUserProperty(key, value);
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(3));
        var result = await _producer.PublishAsync(message, null!, timeout.Token).ConfigureAwait(false);
        if (result.Status != SendStatus.SendOK) throw new InvalidOperationException("RocketMQ 发送失败");
    }

    public ValueTask DisposeAsync()
    {
        _consumer.Dispose();
        _producer.Dispose();
        return ValueTask.CompletedTask;
    }
}
