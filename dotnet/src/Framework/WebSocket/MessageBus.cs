using System.Globalization;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using StackExchange.Redis;
using Yudao.Framework.Mq;
using Yudao.Framework.Sse;

namespace Yudao.Framework.WebSocket;

internal sealed record BusMessage(string? Target, int? UserType, long? UserId, string? MessageType,
    string? MessageContent, string EventId, long? TenantId, long Timestamp);

/// <summary>WebSocket 与 SSE 的广播发送与订阅。Redis 的 SSE 多一层 message。</summary>
internal sealed partial class MessageBus(string kind, bool sse, IBroadcast broadcast, JsonSerializerOptions json,
    Func<BusMessage, Task> deliver, ILogger logger) : IHostedService, IAsyncDisposable
{
    public Task StartAsync(CancellationToken cancellationToken) => broadcast.SubscribeAsync(ReceiveAsync, cancellationToken);

    public Task StopAsync(CancellationToken cancellationToken) => Task.CompletedTask;

    public ValueTask DisposeAsync() => broadcast.DisposeAsync();

    internal Task SendAsync(BusMessage message)
    {
        var headers = new Dictionary<string, string>(StringComparer.Ordinal);
        if (message.TenantId is { } tenant) headers["tenant-id"] = tenant.ToString(CultureInfo.InvariantCulture);
        var body = new Dictionary<string, object?>(StringComparer.Ordinal);
        if (kind == "redis" && !sse) body["headers"] = headers;
        body[sse ? "connectionId" : "sessionId"] = message.Target;
        body["userType"] = message.UserType;
        body["userId"] = message.UserId;
        body["messageType"] = message.MessageType;
        body["messageContent"] = message.MessageContent;
        body["eventId"] = message.EventId;
        body["tenantId"] = message.TenantId;
        body["timestamp"] = message.Timestamp;
        if (kind == "redis" && sse)
        {
            body = new Dictionary<string, object?>(StringComparer.Ordinal) { ["headers"] = headers, ["message"] = body };
        }
        if (kind is "kafka" or "rabbitmq")
        {
            var sender = kind == "kafka" ? "Kafka" : "RabbitMQ";
            var domain = sse ? "sse.core.message.SseMessage" : $"websocket.core.sender.{kind}.{sender}WebSocketMessage";
            headers["__TypeId__"] = "cn.iocoder.yudao.framework." + domain;
        }
        return broadcast.PublishAsync(JsonSerializer.SerializeToUtf8Bytes(body, json), headers);
    }

    private async Task ReceiveAsync(byte[] payload, string? tenant)
    {
        BusMessage message;
        try
        {
            Wire? body;
            string? header;
            if (kind == "redis" && sse)
            {
                var envelope = JsonSerializer.Deserialize<RedisSse>(payload, json);
                body = envelope?.Message;
                header = envelope?.Headers?.GetValueOrDefault("tenant-id").ToString();
            }
            else
            {
                body = JsonSerializer.Deserialize<Wire>(payload, json);
                header = body?.Headers?.GetValueOrDefault("tenant-id") ?? tenant;
            }
            if (body is null) throw new JsonException();
            var tenantId = body.TenantId;
            var fallback = !sse && tenantId is null;
            // Java 在消费前解析租户头，不是整数就不投递，与消息体有没有租户无关；Kafka、RabbitMQ 的空串同样抛错。
            // RocketMQ 客户端吞掉钩子的异常，只在需要用头补租户时解析。
            if (header is not null && (fallback || kind != "rocketmq") && (header.Length > 0 || kind is "kafka" or "rabbitmq"))
            {
                var parsed = long.Parse(header, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture);
                if (fallback) tenantId = parsed;
            }
            message = new BusMessage(sse ? body.ConnectionId : body.SessionId, body.UserType, body.UserId, body.MessageType,
                body.MessageContent, body.EventId ?? "", tenantId, body.Timestamp ?? 0);
        }
        catch (Exception ex) when (ex is JsonException or FormatException or OverflowException)
        {
            LogInvalid(logger, ex.GetType().Name);
            return;
        }
        await deliver(message).ConfigureAwait(false);
    }

    private sealed record RedisSse(Wire? Message, Dictionary<string, JsonElement>? Headers);
    private sealed record Wire(string? SessionId, string? ConnectionId,
        [property: JsonNumberHandling(JsonNumberHandling.AllowReadingFromString)] int? UserType, long? UserId,
        string? MessageType, string? MessageContent, string? EventId, long? TenantId, long? Timestamp,
        Dictionary<string, string>? Headers);

    [LoggerMessage(Level = LogLevel.Warning, Message = "丢弃无效的推送报文 {Reason}")]
    private static partial void LogInvalid(ILogger logger, string reason);
}

public static class MessageBusExtensions
{
    public static IServiceCollection AddYudaoMessageBus(this IServiceCollection services, Func<string, string?> env, bool enableWebSocket, bool enableSse)
    {
        var ws = SenderOptions.Read(env, "websocket");
        var sse = SenderOptions.Read(env, "sse");
        if (enableWebSocket) AddSender(services, ws, false);
        if (enableSse) AddSender(services, sse, true);
        return services;
    }

    private static void AddSender(IServiceCollection services, SenderOptions options, bool sse)
    {
        if (options.Kind == "local") return;
        services.AddSingleton<IHostedService>(provider =>
        {
            var logger = provider.GetRequiredService<ILogger<MessageBus>>();
            var json = provider.GetRequiredService<IOptions<JsonOptions>>().Value.JsonSerializerOptions;
            IBroadcast broadcast = options.Kind switch
            {
                "redis" => new RedisBroadcast(provider.GetRequiredService<IConnectionMultiplexer>(), sse ? "RedisSseMessage" : "RedisWebSocketMessage"),
                "rabbitmq" => new RabbitMqBroadcast(options),
                "kafka" => new KafkaBroadcast(options, logger),
                "rocketmq" => new RocketMqBroadcast(options),
                _ => throw new InvalidOperationException("未知推送方式"),
            };
            if (sse)
            {
                var sender = provider.GetRequiredService<SseMessageSender>();
                return sender.Bus = new MessageBus(options.Kind, true, broadcast, json, sender.ReceiveAsync, logger);
            }
            var ws = provider.GetRequiredService<WebSocketMessageSender>();
            return ws.Bus = new MessageBus(options.Kind, false, broadcast, json, ws.ReceiveAsync, logger);
        });
    }
}
