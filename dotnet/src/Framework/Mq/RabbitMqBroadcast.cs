using System.Text;
using RabbitMQ.Client;
using RabbitMQ.Client.Events;

namespace Yudao.Framework.Mq;

internal sealed class RabbitMqBroadcast(SenderOptions options) : IBroadcast
{
    /// <summary>一次发布的总时限，含排队。broker 因内存或磁盘告警停止读取时，确认一直不返回。</summary>
    internal static readonly TimeSpan PublishTimeout = TimeSpan.FromSeconds(5);

    private readonly SemaphoreSlim _publishing = new(1);
    private IConnection? _connection;
    private IChannel? _publisher;
    private IChannel? _subscriber;

    public async Task SubscribeAsync(Func<byte[], string?, Task> receive, CancellationToken cancellationToken)
    {
        var factory = new ConnectionFactory { Uri = new Uri(options.Address), NetworkRecoveryInterval = TimeSpan.FromSeconds(1) };
        _connection = await factory.CreateConnectionAsync(cancellationToken).ConfigureAwait(false);
        _subscriber = await _connection.CreateChannelAsync(cancellationToken: cancellationToken).ConfigureAwait(false);
        await _subscriber.ExchangeDeclareAsync(options.Exchange, ExchangeType.Topic, durable: true, cancellationToken: cancellationToken).ConfigureAwait(false);
        var queue = $"{options.Queue}-{Guid.NewGuid()}";
        await _subscriber.QueueDeclareAsync(queue, durable: true, exclusive: false, autoDelete: true, cancellationToken: cancellationToken).ConfigureAwait(false);
        await _subscriber.QueueBindAsync(queue, options.Exchange, "", cancellationToken: cancellationToken).ConfigureAwait(false);
        var consumer = new AsyncEventingBasicConsumer(_subscriber);
        consumer.ReceivedAsync += async (_, item) =>
        {
            string? tenant = null;
            if (item.BasicProperties.Headers?.TryGetValue("tenant-id", out var value) == true)
            {
                tenant = value is byte[] bytes ? Encoding.UTF8.GetString(bytes) : value?.ToString();
            }
            await receive(item.Body.ToArray(), tenant).ConfigureAwait(false);
            await _subscriber.BasicAckAsync(item.DeliveryTag, false, item.CancellationToken).ConfigureAwait(false);
        };
        await _subscriber.BasicConsumeAsync(queue, false, consumer, cancellationToken).ConfigureAwait(false);
    }

    public async Task PublishAsync(byte[] body, Dictionary<string, string> headers)
    {
        var properties = new BasicProperties
        {
            ContentType = "application/json",
            ContentEncoding = "UTF-8",
            Persistent = true,
            Headers = headers.ToDictionary(entry => entry.Key, entry => (object?)entry.Value, StringComparer.Ordinal)
        };
        using var timeout = new CancellationTokenSource(PublishTimeout);
        try
        {
            await _publishing.WaitAsync(timeout.Token).ConfigureAwait(false);
            try
            {
                if (_publisher is not { IsOpen: true })
                {
                    if (_publisher is not null) await _publisher.DisposeAsync().ConfigureAwait(false);
                    _publisher = await _connection!.CreateChannelAsync(new CreateChannelOptions(true, true), timeout.Token).ConfigureAwait(false);
                }
                await _publisher.BasicPublishAsync(options.Exchange, "", false, properties, body, timeout.Token).ConfigureAwait(false);
            }
            finally
            {
                _publishing.Release();
            }
        }
        catch (OperationCanceledException exception) when (timeout.IsCancellationRequested)
        {
            // 消息可能已写给 broker，不重发，避免重复推送
            throw new TimeoutException("RabbitMQ 发布超时", exception);
        }
    }

    public async ValueTask DisposeAsync()
    {
        if (_publisher is not null) await _publisher.DisposeAsync().ConfigureAwait(false);
        if (_subscriber is not null) await _subscriber.DisposeAsync().ConfigureAwait(false);
        if (_connection is not null) await _connection.DisposeAsync().ConfigureAwait(false);
        _publishing.Dispose();
    }
}
