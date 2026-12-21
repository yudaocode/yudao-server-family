using System.Text;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Mq;
using Yudao.Framework.Web.Json;
using Yudao.Framework.WebSocket;

namespace Yudao.UnitTests.WebSocket;

/// <summary>9be291b8 的 RedisWebSocketMessage、RedisSseMessage 与 Spring 消息头。</summary>
public sealed class MessageBusTests
{
    private sealed class Broadcast : IBroadcast
    {
        public Func<byte[], string?, Task> Receive { get; private set; } = null!;
        public byte[] Body { get; private set; } = [];
        public Dictionary<string, string> Headers { get; private set; } = [];

        public Task SubscribeAsync(Func<byte[], string?, Task> receive, CancellationToken cancellationToken)
        {
            Receive = receive;
            return Task.CompletedTask;
        }

        public Task PublishAsync(byte[] body, Dictionary<string, string> headers)
        {
            Body = body;
            Headers = headers;
            return Receive(body, headers.GetValueOrDefault("tenant-id"));
        }

        public ValueTask DisposeAsync() => ValueTask.CompletedTask;
    }

    [Theory]
    [InlineData("redis", true)]
    [InlineData("redis", false)]
    [InlineData("kafka", true)]
    [InlineData("kafka", false)]
    [InlineData("rabbitmq", true)]
    [InlineData("rabbitmq", false)]
    [InlineData("rocketmq", true)]
    [InlineData("rocketmq", false)]
    public async Task BroadcastWireAsync(string kind, bool sse)
    {
        var channel = new Broadcast();
        var received = new List<BusMessage>();
        await using var bus = new MessageBus(kind, sse, channel, JsonWire.Create(new AppClock(TimeZoneInfo.Utc)),
            item => { received.Add(item); return Task.CompletedTask; }, NullLogger.Instance);
        await bus.StartAsync(TestContext.Current.CancellationToken);
        var message = new BusMessage(null, 2, 9007199254740993, "notice-push", "{\"id\":1}", "e1", 1, 1700000000000);
        await bus.SendAsync(message);
        var target = sse ? "connectionId" : "sessionId";
        var plain = "{\"" + target + "\":null,\"userType\":2,\"userId\":\"9007199254740993\",\"messageType\":\"notice-push\","
            + "\"messageContent\":\"{\\\"id\\\":1}\",\"eventId\":\"e1\",\"tenantId\":1,\"timestamp\":1700000000000}";
        if (kind == "redis")
        {
            plain = "{\"headers\":{\"tenant-id\":\"1\"}," + (sse ? "\"message\":" + plain + "}" : plain[1..]);
        }
        Assert.Equal(plain, Encoding.UTF8.GetString(channel.Body));
        Assert.Equal(message, Assert.Single(received));
        Assert.Equal("1", channel.Headers["tenant-id"]);
        if (kind is "kafka" or "rabbitmq")
        {
            Assert.EndsWith(sse ? "SseMessage" : "WebSocketMessage", channel.Headers["__TypeId__"], StringComparison.Ordinal);
        }
        await channel.Receive("{"u8.ToArray(), null);
        Assert.Single(received);
        if (kind != "redis")
        {
            await channel.Receive("{\"userType\":\"2\"}"u8.ToArray(), "5");
            Assert.Equal(sse ? null : 5L, received[1].TenantId);
        }
    }
}
