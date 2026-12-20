using System.Collections.Concurrent;
using Microsoft.Extensions.Logging;
using Xunit;
using Yudao.Framework.OperateLog;

namespace Yudao.UnitTests.OperateLog;

/// <summary>
/// 操作日志分发：写入失败不外抛，应用日志只记安全文本（类型与调用栈），不带异常消息里可能回显的写入值，也不把异常对象交给日志框架。
/// </summary>
public class OperateLogDispatcherTests
{
    private const string Secret = "synthetic-secret-7f3a";

    private sealed class FailingWriter(Exception exception) : IOperateLogWriter
    {
        public Task CreateOperateLogsAsync(long tenantId, OperateLogRequest request, IReadOnlyList<OperateLogRecord> records) =>
            Task.FromException(exception);
    }

    private sealed class CapturingLogger : ILogger<OperateLogDispatcher>
    {
        public ConcurrentQueue<(LogLevel Level, string Message, Exception? Exception)> Entries { get; } = new();

        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;

        public bool IsEnabled(LogLevel logLevel) => true;

        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter) =>
            Entries.Enqueue((logLevel, formatter(state, exception), exception));
    }

    [Fact]
    public async Task WriteFailureLogsOnlySafeText()
    {
        var failure = new InvalidOperationException("Duplicate entry '" + Secret + "'", new FormatException("inner " + Secret));
        var logger = new CapturingLogger();
        var dispatcher = new OperateLogDispatcher(new FailingWriter(failure), logger);

        await dispatcher.DispatchAsync(1, new OperateLogRequest(1, 2, "POST", "/admin-api/system/role/create", "127.0.0.1", "ua"),
            new OperateLogRecord("SYSTEM 角色", "创建角色", 1, "创建了角色"));

        var entry = Assert.Single(logger.Entries);
        Assert.Equal(LogLevel.Error, entry.Level);
        Assert.Null(entry.Exception);
        Assert.Contains("url=/admin-api/system/role/create count=1", entry.Message, StringComparison.Ordinal);
        Assert.Contains("System.InvalidOperationException", entry.Message, StringComparison.Ordinal);
        Assert.Contains(" ---> System.FormatException", entry.Message, StringComparison.Ordinal);
        Assert.DoesNotContain(Secret, entry.Message, StringComparison.Ordinal);
    }
}
