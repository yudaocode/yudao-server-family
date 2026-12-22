using System.Collections.Concurrent;
using System.Diagnostics;
using System.Text;
using Xunit;
using Yudao.Framework.Mq;

namespace Yudao.UnitTests.Mq;

/// <summary>
/// 真实 RabbitMQ、RocketMQ 上的发布时限与断线恢复。由 scripts/mq-test.sh 启动本轮专用的容器后运行，没有给出地址时跳过。
/// </summary>
public sealed class BrokerRecoveryTests
{
    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    /// <summary>内存告警时 broker 不再读取，发布的确认一直不返回：并发发布都在时限内报超时，告警解除后恢复。</summary>
    [Fact]
    public async Task RabbitPublishIsBoundedWhileBrokerIsBlocked()
    {
        var (options, container) = Rabbit();
        var received = new ConcurrentQueue<string>();
        await using var broadcast = new RabbitMqBroadcast(options);
        await broadcast.SubscribeAsync(Collect(received), Ct);
        await PublishAsync(broadcast, "before");
        await WaitForAsync(() => received.Contains("before"));

        await RabbitCtlAsync(container, "set_vm_memory_high_watermark", "0");
        try
        {
            await Task.Delay(1000, Ct);
            var started = Stopwatch.GetTimestamp();
            var blocked = Enumerable.Range(0, 3).Select(i => PublishAsync(broadcast, "blocked" + i)).ToArray();
            foreach (var publish in blocked)
            {
#pragma warning disable VSTHRD003 // 上面刚发起的发布
                await Assert.ThrowsAsync<TimeoutException>(() => publish);
#pragma warning restore VSTHRD003
            }
            // 排队也算在时限内，三个调用不会依次各等一轮
            Assert.InRange(Stopwatch.GetElapsedTime(started), TimeSpan.FromSeconds(4), RabbitMqBroadcast.PublishTimeout * 2);
        }
        finally
        {
            await RabbitCtlAsync(container, "set_vm_memory_high_watermark", "0.6");
        }
        await PublishUntilReceivedAsync(broadcast, received, "after");
    }

    /// <summary>broker 停止超过自动重连的间隔再恢复：重连、重建广播队列后继续收发。</summary>
    [Fact]
    public async Task RabbitRecoversAfterBrokerRestart()
    {
        var (options, container) = Rabbit();
        var received = new ConcurrentQueue<string>();
        await using var broadcast = new RabbitMqBroadcast(options);
        await broadcast.SubscribeAsync(Collect(received), Ct);
        await PublishAsync(broadcast, "before");
        await WaitForAsync(() => received.Contains("before"));

        await RabbitCtlAsync(container, "stop_app");
        try
        {
            var started = Stopwatch.GetTimestamp();
            await Assert.ThrowsAnyAsync<Exception>(() => PublishAsync(broadcast, "stopped"));
            Assert.InRange(Stopwatch.GetElapsedTime(started), TimeSpan.Zero, RabbitMqBroadcast.PublishTimeout * 2);
            await Task.Delay(TimeSpan.FromSeconds(15), Ct);
        }
        finally
        {
            await RabbitCtlAsync(container, "start_app");
        }
        await PublishUntilReceivedAsync(broadcast, received, "after");
    }

    /// <summary>空闲超过 broker 的 120 秒空闲断开时限后，第一次发布仍能送达。</summary>
    [Fact]
    public async Task RocketStaysConnectedWhenIdle()
    {
        var address = Environment.GetEnvironmentVariable("YUDAO_IT_ROCKETMQ_NAME_SERVER");
        Assert.SkipWhen(string.IsNullOrEmpty(address), "没有 YUDAO_IT_ROCKETMQ_NAME_SERVER，用 scripts/mq-test.sh 运行");
        var options = SenderOptions.Read(name => name switch
        {
            "YUDAO_WEBSOCKET_SENDER_TYPE" => "rocketmq",
            "YUDAO_ROCKETMQ_NAME_SERVER" => address,
            _ => null,
        }, "websocket");
        var received = new ConcurrentQueue<string>();
        await using var broadcast = new RocketMqBroadcast(options);
        await broadcast.SubscribeAsync(Collect(received), Ct);
        await PublishUntilReceivedAsync(broadcast, received, "before");

        await Task.Delay(TimeSpan.FromSeconds(150), Ct);
        await PublishAsync(broadcast, "after-idle");
        await WaitForAsync(() => received.Contains("after-idle"));
    }

    private static (SenderOptions Options, string Container) Rabbit()
    {
        var url = Environment.GetEnvironmentVariable("YUDAO_IT_RABBITMQ_URL");
        var container = Environment.GetEnvironmentVariable("YUDAO_IT_RABBITMQ_CONTAINER");
        Assert.SkipWhen(string.IsNullOrEmpty(url) || string.IsNullOrEmpty(container), "没有 YUDAO_IT_RABBITMQ_URL，用 scripts/mq-test.sh 运行");
        return (SenderOptions.Read(name => name switch
        {
            "YUDAO_WEBSOCKET_SENDER_TYPE" => "rabbitmq",
            "YUDAO_RABBITMQ_URL" => url,
            _ => null,
        }, "websocket"), container!);
    }

    private static Func<byte[], string?, Task> Collect(ConcurrentQueue<string> received) => (body, _) =>
    {
        received.Enqueue(Encoding.UTF8.GetString(body));
        return Task.CompletedTask;
    };

    private static Task PublishAsync(IBroadcast broadcast, string text) => broadcast.PublishAsync(Encoding.UTF8.GetBytes(text), []);

    /// <summary>恢复期间的发布可以失败，60 秒内必须有一条送达。</summary>
    private static async Task PublishUntilReceivedAsync(IBroadcast broadcast, ConcurrentQueue<string> received, string prefix)
    {
        var started = Stopwatch.GetTimestamp();
        Exception? last = null;
        for (var i = 0; Stopwatch.GetElapsedTime(started) < TimeSpan.FromSeconds(60); i++)
        {
            try
            {
                await PublishAsync(broadcast, prefix + i);
            }
#pragma warning disable CA1031 // 重连完成前的失败种类不限
            catch (Exception error)
#pragma warning restore CA1031
            {
                last = error;
            }
            await Task.Delay(500, Ct);
            if (received.Any(text => text.StartsWith(prefix, StringComparison.Ordinal)))
            {
                return;
            }
        }
        Assert.Fail("60 秒内没有恢复：" + last);
    }

    private static async Task WaitForAsync(Func<bool> condition)
    {
        var started = Stopwatch.GetTimestamp();
        while (!condition())
        {
            Assert.True(Stopwatch.GetElapsedTime(started) < TimeSpan.FromSeconds(15), "等待消息超时");
            await Task.Delay(50, Ct);
        }
    }

    private static async Task RabbitCtlAsync(string container, params string[] arguments)
    {
        var start = new ProcessStartInfo("docker") { RedirectStandardError = true, RedirectStandardOutput = true };
        foreach (var argument in (string[])["exec", container, "rabbitmqctl", .. arguments])
        {
            start.ArgumentList.Add(argument);
        }
        using var process = Process.Start(start)!;
        var output = process.StandardOutput.ReadToEndAsync(Ct);
        var error = await process.StandardError.ReadToEndAsync(Ct);
        await process.WaitForExitAsync(Ct);
        Assert.True(process.ExitCode == 0, await output + error);
    }
}
