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

    /// <summary>
    /// 租户头不是整数时不投递，消息体带租户也一样（TenantRedisMessageInterceptor、InvocableHandlerMethod#parseTenantId）。Redis 的空串当作没有头，
    /// Kafka、RabbitMQ 的空串抛错。RocketMQ 客户端吞掉钩子异常，照常投递；WebSocket 消息体没有租户时 Java 会成为系统级广播，这里不投递。
    /// </summary>
    [Theory]
    [InlineData("redis", true, "oops", null, false)]
    [InlineData("redis", true, "oops", "1", false)]
    [InlineData("redis", true, " 5", null, false)]
    [InlineData("redis", true, "", null, true)]
    [InlineData("redis", true, "5", null, true)]
    [InlineData("redis", false, "oops", null, false)]
    [InlineData("redis", false, "oops", "1", false)]
    [InlineData("redis", false, " 5", null, false)]
    [InlineData("redis", false, "", "1", true)]
    [InlineData("kafka", true, "oops", null, false)]
    [InlineData("kafka", true, "", null, false)]
    [InlineData("kafka", false, "oops", "1", false)]
    [InlineData("kafka", false, "", null, false)]
    [InlineData("rabbitmq", true, "oops", null, false)]
    [InlineData("rabbitmq", true, "", null, false)]
    [InlineData("rabbitmq", false, "oops", "1", false)]
    [InlineData("rabbitmq", false, "", null, false)]
    [InlineData("rocketmq", true, "oops", null, true)]
    [InlineData("rocketmq", false, "oops", "1", true)]
    [InlineData("rocketmq", false, "oops", null, false)]
    public async Task TenantHeaderAsync(string kind, bool sse, string header, string? tenantId, bool delivered)
    {
        var received = await ReceiveAsync(kind, sse, "\"" + header + "\"", header, tenantId);
        Assert.Equal(delivered ? 1 : 0, received.Count);
        // SSE 只看消息体的租户，合法的头也不用来补
        if (delivered) Assert.Equal(tenantId is null ? null : 1L, received[0].TenantId);
    }

    /// <summary>Jackson 把数字读进字符串字段，SSE 外层的数字头照常投递。</summary>
    [Fact]
    public async Task RedisSseNumericTenantHeaderAsync() =>
        Assert.Single(await ReceiveAsync("redis", true, "5", null, "1"));

    private static async Task<List<BusMessage>> ReceiveAsync(string kind, bool sse, string jsonHeader, string? mqHeader, string? tenantId)
    {
        var channel = new Broadcast();
        var received = new List<BusMessage>();
        await using var bus = new MessageBus(kind, sse, channel, JsonWire.Create(new AppClock(TimeZoneInfo.Utc)),
            item => { received.Add(item); return Task.CompletedTask; }, NullLogger.Instance);
        await bus.StartAsync(TestContext.Current.CancellationToken);
        var fields = "\"userType\":2,\"messageType\":\"x\",\"messageContent\":\"1\",\"tenantId\":" + (tenantId ?? "null") + "}";
        var headers = "{\"headers\":{\"tenant-id\":" + jsonHeader + "},";
        var body = kind != "redis" ? "{" + fields : sse ? headers + "\"message\":{" + fields + "}" : headers + fields;
        await channel.Receive(Encoding.UTF8.GetBytes(body), kind == "redis" ? null : mqHeader);
        return received;
    }
}
