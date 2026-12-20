using System.Collections.Concurrent;
using Microsoft.Extensions.Logging;
using Xunit;
using Yudao.Framework.ApiLog;

namespace Yudao.UnitTests.ApiLog;

/// <summary>
/// API 日志分发器的正常与防御行为：写入失败不外抛、后续照常写；队列满时丢弃而不阻塞提交方，告警限频；停止时排空；
/// 入队的是截断后的记录；停止后提交直接丢弃、不算队列满。
/// </summary>
public class ApiLogDispatcherTests
{
    private sealed class FakeWriter : IApiLogWriter
    {
        public ConcurrentQueue<ApiAccessLogRecord> Access { get; } = new();

        public ConcurrentQueue<ApiErrorLogRecord> Errors { get; } = new();

        public Func<ApiAccessLogRecord, Task>? OnAccess { get; init; }

        public async Task CreateApiAccessLogAsync(ApiAccessLogRecord record, CancellationToken cancellationToken)
        {
            if (OnAccess is not null)
            {
                await OnAccess(record);
            }
            Access.Enqueue(record);
        }

        public Task CreateApiErrorLogAsync(ApiErrorLogRecord record, CancellationToken cancellationToken)
        {
            Errors.Enqueue(record);
            return Task.CompletedTask;
        }
    }

    private sealed class CountingLogger : ILogger<ApiLogDispatcher>
    {
        public ConcurrentQueue<(LogLevel Level, string Message)> Entries { get; } = new();

        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;

        public bool IsEnabled(LogLevel logLevel) => true;

        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter) =>
            Entries.Enqueue((logLevel, formatter(state, exception)));
    }

    private static ApiAccessLogRecord Access(string url, string? requestParams = null) =>
        new() { RequestMethod = "GET", RequestUrl = url, RequestParams = requestParams };

    [Fact]
    public async Task WriterFailureIsLoggedAndLaterRecordsAreWritten()
    {
        var writer = new FakeWriter
        {
            OnAccess = record => record.RequestUrl == "/fail" ? throw new InvalidOperationException("写库失败") : Task.CompletedTask,
        };
        var logger = new CountingLogger();
        var dispatcher = new ApiLogDispatcher(writer, logger, 16, 1);
        dispatcher.SubmitAccess(Access("/fail"));
        dispatcher.SubmitAccess(Access("/ok"));
        dispatcher.SubmitError(new ApiErrorLogRecord { RequestMethod = "POST", RequestUrl = "/error" });
        await dispatcher.StopAsync(TestContext.Current.CancellationToken);

        Assert.Equal(["/ok"], writer.Access.Select(record => record.RequestUrl));
        Assert.Equal(["/error"], writer.Errors.Select(record => record.RequestUrl));
        Assert.Single(logger.Entries, entry => entry.Level == LogLevel.Error && entry.Message.Contains("url=/fail", StringComparison.Ordinal));
    }

    [Fact]
    public async Task FullQueueDropsWithoutBlockingAndRateLimitsWarnings()
    {
        using var gate = new SemaphoreSlim(0);
        using var started = new SemaphoreSlim(0);
        var writer = new FakeWriter
        {
            OnAccess = async _ =>
            {
                started.Release();
                await gate.WaitAsync(TestContext.Current.CancellationToken);
            },
        };
        var logger = new CountingLogger();
        var dispatcher = new ApiLogDispatcher(writer, logger, 2, 1);
        dispatcher.SubmitAccess(Access("/1"));
        Assert.True(await started.WaitAsync(TimeSpan.FromSeconds(30), TestContext.Current.CancellationToken));
        // 工作者卡在第一条：再提交 2 条填满队列，其余 20 条丢弃；提交方立即返回
        var submit = Task.Run(() =>
        {
            for (var index = 2; index <= 23; index++)
            {
                dispatcher.SubmitAccess(Access("/" + index));
            }
        }, TestContext.Current.CancellationToken);
        await submit.WaitAsync(TimeSpan.FromSeconds(30), TestContext.Current.CancellationToken);
        gate.Release(3);
        await dispatcher.StopAsync(TestContext.Current.CancellationToken);

        Assert.Equal(["/1", "/2", "/3"], writer.Access.Select(record => record.RequestUrl));
        var warnings = logger.Entries.Where(entry => entry.Level == LogLevel.Warning).ToList();
        Assert.Single(warnings);
        Assert.Contains("丢弃 1 条", warnings[0].Message, StringComparison.Ordinal);
    }

    [Fact]
    public async Task StopDrainsQueueAndLaterSubmitsAreIgnored()
    {
        var writer = new FakeWriter { OnAccess = _ => Task.Delay(1) };
        var logger = new CountingLogger();
        var dispatcher = new ApiLogDispatcher(writer, logger, 100, 2);
        for (var index = 0; index < 50; index++)
        {
            dispatcher.SubmitAccess(Access("/" + index));
        }
        await dispatcher.StopAsync(TestContext.Current.CancellationToken);
        Assert.Equal(50, writer.Access.Count);

        dispatcher.SubmitAccess(Access("/after-stop"));
        Assert.Equal(50, writer.Access.Count);
        Assert.DoesNotContain(logger.Entries, entry => entry.Level >= LogLevel.Warning);
    }

    [Fact]
    public async Task QueuedRecordIsAlreadyBounded()
    {
        var writer = new FakeWriter();
        var dispatcher = new ApiLogDispatcher(writer, new CountingLogger(), 4, 1);
        dispatcher.SubmitAccess(Access("/long", new string('a', 9000)));
        await dispatcher.StopAsync(TestContext.Current.CancellationToken);
        var written = Assert.Single(writer.Access).RequestParams!;
        Assert.Equal(8000, written.Length);
        Assert.EndsWith("...", written, StringComparison.Ordinal);
    }
}
