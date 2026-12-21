using System.Text;
using Confluent.Kafka;
using Confluent.Kafka.Admin;
using Microsoft.Extensions.Logging;

namespace Yudao.Framework.Mq;

/// <summary>每实例显式分配所有分区，直接读取启动时的高水位之后的消息。</summary>
internal sealed partial class KafkaBroadcast(SenderOptions options, ILogger logger) : IBroadcast
{
    private readonly CancellationTokenSource _stop = new();
    private readonly IProducer<Null, byte[]> _producer = new ProducerBuilder<Null, byte[]>(new ProducerConfig
    {
        BootstrapServers = options.Address,
        MessageTimeoutMs = 10000,
    }).Build();
    private readonly IConsumer<Ignore, byte[]> _consumer = new ConsumerBuilder<Ignore, byte[]>(new ConsumerConfig
    {
        BootstrapServers = options.Address,
        GroupId = options.Group,
        EnableAutoCommit = false,
        EnableAutoOffsetStore = false,
    }).Build();
    private Task? _listener;

    public async Task SubscribeAsync(Func<byte[], string?, Task> receive, CancellationToken cancellationToken)
    {
        var timeout = TimeSpan.FromSeconds(10);
        using var admin = new AdminClientBuilder(new AdminClientConfig { BootstrapServers = options.Address }).Build();
        if (!admin.GetMetadata(timeout).Topics.Exists(t => t.Topic == options.Topic))
        {
            try
            {
                await admin.CreateTopicsAsync([new TopicSpecification { Name = options.Topic, NumPartitions = 1, ReplicationFactor = 1 }],
                    new CreateTopicsOptions { RequestTimeout = timeout }).ConfigureAwait(false);
            }
            catch (CreateTopicsException ex) when (ex.Results.TrueForAll(r => r.Error.Code == ErrorCode.TopicAlreadyExists))
            {
                // 并发启动的另一个实例已建好主题。
            }
        }
        var topic = admin.GetMetadata(options.Topic, timeout).Topics.Single(t => t.Topic == options.Topic);
        if (topic.Error.IsError || topic.Partitions.Count == 0) throw new InvalidOperationException("Kafka 主题未就绪");
        var partitions = topic.Partitions.Select(p => new TopicPartition(options.Topic, p.PartitionId));
        _consumer.Assign(partitions.Select(p => new TopicPartitionOffset(p, _consumer.QueryWatermarkOffsets(p, timeout).High)));
        _listener = Task.Run(() => ListenAsync(receive, _stop.Token), cancellationToken);
    }

    private async Task ListenAsync(Func<byte[], string?, Task> receive, CancellationToken stop)
    {
        while (!stop.IsCancellationRequested)
        {
            try
            {
                var result = _consumer.Consume(stop);
                string? tenant = null;
                if (result.Message.Headers?.TryGetLastBytes("tenant-id", out var value) == true && value is not null)
                {
                    tenant = Encoding.UTF8.GetString(value);
                }
                await receive(result.Message.Value, tenant).ConfigureAwait(false);
            }
            catch (KafkaException ex)
            {
                LogFailed(logger, "消费", ex.Error.Code);
                await Task.Delay(1000, stop).ConfigureAwait(false);
            }
        }
    }

    public async Task PublishAsync(byte[] body, Dictionary<string, string> headers)
    {
        var message = new Message<Null, byte[]> { Value = body, Headers = new Headers() };
        foreach (var (key, value) in headers) message.Headers.Add(key, Encoding.UTF8.GetBytes(value));
        try
        {
            await _producer.ProduceAsync(options.Topic, message).ConfigureAwait(false);
        }
        catch (KafkaException ex)
        {
            LogFailed(logger, "发送", ex.Error.Code);
        }
    }

    public async ValueTask DisposeAsync()
    {
        await _stop.CancelAsync().ConfigureAwait(false);
        if (_listener is not null)
        {
#pragma warning disable VSTHRD003 // 当前订阅自己启动的线程池任务，取消后等待退出再释放消费者
            try { await _listener.ConfigureAwait(false); }
#pragma warning restore VSTHRD003
            catch (OperationCanceledException) when (_stop.IsCancellationRequested) { }
        }
        _consumer.Dispose();
        _producer.Dispose();
        _stop.Dispose();
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "Kafka 广播{Action}失败，错误码 {Code}")]
    private static partial void LogFailed(ILogger logger, string action, ErrorCode code);
}
