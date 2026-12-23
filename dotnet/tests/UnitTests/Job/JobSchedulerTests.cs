#pragma warning disable VSTHRD003 // 测试用 TaskCompletionSource 作门闩：等待的任务由测试自己完成
using System.Collections.Concurrent;
using System.Reflection;
using Microsoft.Extensions.Logging.Abstractions;
using StackExchange.Redis;
using Xunit;
using Yudao.Framework.Job;

namespace Yudao.UnitTests.Job;

/// <summary>
/// <see cref="JobScheduler"/> 的用例，对应 Go <c>framework/job/scheduler_test.go</c>：每次尝试一条执行日志与重试、手动触发排队与不重试、
/// 同一处理器不并发、到点遇忙后补上、暂停恢复、停止与停机的各个期限。执行日志用内存实现，时钟用系统时钟（毫秒级的重试间隔与整秒的 Cron），
/// 计时片段与 Cron 节拍另用手动时钟核对。
/// </summary>
public class JobSchedulerTests
{
    private static readonly TimeSpan Wait = TimeSpan.FromSeconds(10);

    private sealed record LogRecord(long JobId, string HandlerName, string? HandlerParam, int ExecuteIndex)
    {
        public bool Ended { get; set; }

        public bool Success { get; set; }

        public string? Result { get; set; }
    }

    /// <summary>与真实写库一样：令牌已取消时写入失败。</summary>
    private class FakeLogs : IJobLogSink
    {
        private readonly Lock _lock = new();
        private readonly List<LogRecord> _records = [];

        public Exception? CreateError { get; set; }

        public virtual Task<long> CreateJobLogAsync(long jobId, DateTimeOffset beginTime, string handlerName, string? handlerParam, int executeIndex,
            CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();
            if (CreateError is { } error)
            {
                throw error;
            }
            lock (_lock)
            {
                _records.Add(new LogRecord(jobId, handlerName, handlerParam, executeIndex));
                return Task.FromResult((long)_records.Count);
            }
        }

        public Task UpdateJobLogResultAsync(long logId, DateTimeOffset endTime, int duration, bool success, string? result,
            CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();
            lock (_lock)
            {
                var record = _records[(int)logId - 1];
                record.Ended = true;
                record.Success = success;
                record.Result = result;
            }
            return Task.CompletedTask;
        }

        public LogRecord[] Snapshot()
        {
            lock (_lock)
            {
                return [.. _records.Select(record => record with { Ended = record.Ended, Success = record.Success, Result = record.Result })];
            }
        }
    }

    /// <summary>创建执行日志时先通知 Entered，再等 Gate 打开。</summary>
    private sealed class GatedLogs : FakeLogs
    {
        public TaskCompletionSource Entered { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public TaskCompletionSource Gate { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public override async Task<long> CreateJobLogAsync(long jobId, DateTimeOffset beginTime, string handlerName, string? handlerParam,
            int executeIndex, CancellationToken cancellationToken)
        {
            Entered.TrySetResult();
            await Gate.Task.ConfigureAwait(false);
            return await base.CreateJobLogAsync(jobId, beginTime, handlerName, handlerParam, executeIndex, cancellationToken).ConfigureAwait(false);
        }
    }

    private sealed class FuncHandler(string name, Func<string?, CancellationToken, Task<string?>> run) : IJobHandler
    {
        public string Name => name;

        public Task<string?> ExecuteAsync(string? param, CancellationToken cancellationToken) => run(param, cancellationToken);
    }

    private static FuncHandler Handler(string name, Func<string?, CancellationToken, Task<string?>> run) => new(name, run);

    private static JobScheduler NewScheduler(IJobLogSink logs, IEnumerable<IJobHandler>? handlers = null, TimeProvider? time = null,
        TimeSpan? stopGrace = null) =>
        new(handlers ?? [], logs, TimeZoneInfo.Utc, NullLogger<JobScheduler>.Instance, time) { StopGrace = stopGrace ?? TimeSpan.FromSeconds(3) };

    /// <summary>不经计时直接触发一次，处理器空闲时立即开始。</summary>
    private static Task<DateTimeOffset?> FireAsync(JobScheduler scheduler, JobDefinition definition) =>
        scheduler.FireAsync(definition, null, DateTimeOffset.UtcNow);

    private static async Task WaitForAsync(Func<bool> condition, TimeSpan? timeout = null)
    {
        var deadline = DateTime.UtcNow + (timeout ?? Wait);
        while (!condition())
        {
            Assert.True(DateTime.UtcNow < deadline, "等待条件超时");
            await Task.Delay(5, TestContext.Current.CancellationToken);
        }
    }

    private static async Task StopNowAsync(JobScheduler scheduler)
    {
        using var source = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        source.CancelAfter(TimeSpan.FromSeconds(5));
        Assert.True(await scheduler.StopAsync(source.Token), "调度器未能在时限内停止");
    }

    /// <summary>主机在容器释放调度器之后才调用停止（集成夹具清理时出现过）：Standby、StopAsync 直接返回，不抛 ObjectDisposedException。</summary>
    [Fact]
    public async Task StopAfterDisposeIsNoop()
    {
        var scheduler = NewScheduler(new FakeLogs());
        scheduler.Dispose();
        scheduler.Dispose();
        scheduler.Standby();
        Assert.True(await scheduler.StopAsync(TestContext.Current.CancellationToken));
    }

    [Fact]
    public async Task RetryWritesOneLogPerAttempt()
    {
        var calls = 0;
        var logs = new FakeLogs();
        using var scheduler = NewScheduler(logs, [Handler("flaky", (_, _) =>
        {
            if (Interlocked.Increment(ref calls) < 3)
            {
                throw new InvalidOperationException("boom");
            }
            return Task.FromResult<string?>("ok");
        })]);
        await FireAsync(scheduler, new JobDefinition(7, "flaky", "p", "", 5, 10));
        await WaitForAsync(() => logs.Snapshot() is { Length: 3 } records && records[2].Ended);
        var snapshot = logs.Snapshot();
        for (var i = 0; i < snapshot.Length; i++)
        {
            Assert.Equal((i + 1, 7L, "p", true), (snapshot[i].ExecuteIndex, snapshot[i].JobId, snapshot[i].HandlerParam, snapshot[i].Ended));
        }
        Assert.False(snapshot[0].Success);
        Assert.Equal("boom", snapshot[0].Result);
        Assert.True(snapshot[2].Success);
        Assert.Equal("ok", snapshot[2].Result);
        await StopNowAsync(scheduler);
    }

    [Fact]
    public async Task RetryStopsAtRetryCount()
    {
        var logs = new FakeLogs();
        using var scheduler = NewScheduler(logs);
        await FireAsync(scheduler, new JobDefinition(1, "missing", null, "", 2, 0));
        await WaitForAsync(() => logs.Snapshot() is { Length: 3 } records && records[2].Ended);
        await Task.Delay(50, TestContext.Current.CancellationToken);
        var records = logs.Snapshot();
        Assert.Equal(3, records.Length);
        Assert.False(records[0].Success);
        Assert.Equal("NoSuchBeanDefinitionException: No bean named 'missing' available", records[0].Result);
        await StopNowAsync(scheduler);
    }

    [Fact]
    public async Task NullResultIsNotWritten()
    {
        var logs = new FakeLogs();
        using var scheduler = NewScheduler(logs, [Handler("nil", (_, _) => Task.FromResult<string?>(null))]);
        scheduler.Trigger(new JobDefinition(1, "nil", null, "", 0, 0));
        await WaitForAsync(() => logs.Snapshot() is { Length: 1 } records && records[0].Ended);
        var record = logs.Snapshot()[0];
        Assert.True(record.Success);
        Assert.Null(record.Result);
        await StopNowAsync(scheduler);
    }

    [Fact]
    public async Task HandlerExceptionIsRecordedAsFailureWithoutRetryForTrigger()
    {
        var logs = new FakeLogs();
        using var scheduler = NewScheduler(logs, [Handler("bad", (_, _) => throw new InvalidOperationException("bad"))]);
        scheduler.Trigger(new JobDefinition(1, "bad", null, "", 3, 0));
        await WaitForAsync(() => logs.Snapshot() is { Length: 1 } records && records[0].Ended);
        await Task.Delay(50, TestContext.Current.CancellationToken);
        var records = logs.Snapshot();
        Assert.Single(records);
        Assert.False(records[0].Success);
        Assert.Equal("bad", records[0].Result);
        await StopNowAsync(scheduler);
    }

    [Fact]
    public async Task LogCreateFailureSkipsHandler()
    {
        var calls = 0;
        var logs = new FakeLogs { CreateError = new InvalidOperationException("db down") };
        using var scheduler = NewScheduler(logs, [Handler("h", (_, _) =>
        {
            Interlocked.Increment(ref calls);
            return Task.FromResult<string?>(null);
        })]);
        await FireAsync(scheduler, new JobDefinition(1, "h", null, "", 1, 0));
        await StopNowAsync(scheduler);
        Assert.Equal(0, calls);
    }

    [Fact]
    public async Task BusyHandlerQueuesTrigger()
    {
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var calls = 0;
        var logs = new FakeLogs();
        using var scheduler = NewScheduler(logs, [Handler("slow", async (_, _) =>
        {
            if (Interlocked.Increment(ref calls) == 1)
            {
                await release.Task;
            }
            return null;
        })]);
        var definition = new JobDefinition(1, "slow", null, "", 0, 0);
        await FireAsync(scheduler, definition);
        await WaitForAsync(() => Volatile.Read(ref calls) == 1);
        scheduler.Trigger(definition); // 排队
        await Task.Delay(50, TestContext.Current.CancellationToken);
        Assert.Equal(1, Volatile.Read(ref calls));
        release.SetResult();
        await WaitForAsync(() => Volatile.Read(ref calls) == 2);
        await Task.Delay(50, TestContext.Current.CancellationToken);
        Assert.Equal(2, Volatile.Read(ref calls));
        Assert.Equal(2, logs.Snapshot().Length);
        await StopNowAsync(scheduler);
    }

    private static readonly JobDefinition EverySecond = new(1, "slow", null, "* * * * * ?", 0, 0);

    /// <summary>手动时钟，处理器等 Release 才结束。第一次触发设在一年后，计时循环不参与，由用例直接触发。</summary>
    private static (JobScheduler Scheduler, ManualTime Time, JobScheduler.Entry Entry, TaskCompletionSource Release) NewBusy()
    {
        var time = new ManualTime();
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var scheduler = NewScheduler(new FakeLogs(), [Handler("slow", async (_, _) =>
        {
            await release.Task;
            return null;
        })], time);
        Assert.True(scheduler.ScheduleFirst(EverySecond, time.GetUtcNow().AddYears(1)));
        return (scheduler, time, scheduler.EntryOf(1)!, release);
    }

    /// <summary>上一次还没执行完时到点的触发等它结束；逾期不到 60 秒按原计划时刻执行，满 60 秒按最后一个计划时刻只执行一次（Quartz 的 misfire）。</summary>
    [Theory]
    [InlineData(60, 1)]
    [InlineData(61, 61)]
    public async Task OverlappingFireWaitsForTheCurrentOne(int busySeconds, int expectedSecond)
    {
        var (scheduler, time, entry, release) = NewBusy();
        using (scheduler)
        {
            var at = time.GetUtcNow();
            Assert.Equal(at, await scheduler.FireAsync(EverySecond, entry, at));
            var waiting = scheduler.FireAsync(EverySecond, entry, at.AddSeconds(1));
            Assert.False(waiting.IsCompleted, "上一次还没结束，应当等待而不是跳过");
            time.Advance(TimeSpan.FromSeconds(busySeconds));
            release.SetResult();
            Assert.Equal(at.AddSeconds(expectedSecond), await waiting.WaitAsync(Wait, TestContext.Current.CancellationToken));
            await StopNowAsync(scheduler);
        }
    }

    /// <summary>计时循环按计划时刻逐次补上：第一次执行期间错过 00:00:02、00:00:03，时钟停在 00:00:03 放行，共执行三次，下一次在 00:00:04。</summary>
    [Fact]
    public async Task MissedFiresAreCaughtUpInOrder()
    {
        var time = new ManualTime();
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var calls = 0;
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("slow", async (_, _) =>
        {
            Interlocked.Increment(ref calls);
            await release.Task;
            return null;
        })], time);
        Assert.True(scheduler.Schedule(EverySecond));
        await time.WaitForPendingTimerAsync(0, TestContext.Current.CancellationToken);
        time.Advance(TimeSpan.FromSeconds(1));
        await WaitForAsync(() => Volatile.Read(ref calls) == 1);
        await time.WaitForPendingTimerAsync(0, TestContext.Current.CancellationToken);
        time.Advance(TimeSpan.FromSeconds(2));
        release.SetResult();
        await WaitForAsync(() => Volatile.Read(ref calls) == 3);
        var (_, due) = await time.WaitForPendingTimerAsync(0, TestContext.Current.CancellationToken);
        Assert.Equal(TimeSpan.FromSeconds(4), due);
        Assert.Equal(3, Volatile.Read(ref calls));
        await StopNowAsync(scheduler);
    }

    /// <summary>等待处理器空闲时暂停、删除或修改：这一次不再触发。之后恢复的接着错过的那一次，删除后重建与修改的从当前时刻起算。</summary>
    [Theory]
    [InlineData("pause", 1)]
    [InlineData("remove", 6)]
    [InlineData("update", 6)]
    public async Task StoppedWhileWaitingDoesNotFire(string action, int nextSecond)
    {
        var (scheduler, time, entry, release) = NewBusy();
        using (scheduler)
        {
            var at = time.GetUtcNow();
            Assert.Equal(at, await scheduler.FireAsync(EverySecond, entry, at));
            var waiting = scheduler.FireAsync(EverySecond, entry, at.AddSeconds(1));
            time.Advance(TimeSpan.FromSeconds(5));
            Assert.False(waiting.IsCompleted, "上一次还没结束，应当等待而不是跳过");
            switch (action)
            {
                case "pause":
                    scheduler.Unschedule(1);
                    break;
                case "remove":
                    scheduler.Remove(1);
                    break;
                default:
                    Assert.True(scheduler.Schedule(EverySecond with { RetryCount = 1 }));
                    break;
            }
            Assert.Null(await waiting.WaitAsync(Wait, TestContext.Current.CancellationToken));
            Assert.True(scheduler.Schedule(EverySecond));
            Assert.Equal(at.AddSeconds(nextSecond), scheduler.EntryOf(1)!.First);
            release.SetResult();
            await StopNowAsync(scheduler);
        }
    }

    /// <summary>恢复后从暂停期间错过的第一次接着触发，逾期满 60 秒只补最后一次。</summary>
    [Theory]
    [InlineData(60, 1)]
    [InlineData(61, 61)]
    public async Task ResumeStartsFromTheMissedFire(int pausedSeconds, int expectedSecond)
    {
        var (scheduler, time, entry, release) = NewBusy();
        using (scheduler)
        {
            release.SetResult();
            var at = time.GetUtcNow();
            Assert.Equal(at, await scheduler.FireAsync(EverySecond, entry, at));
            scheduler.Unschedule(1);
            time.Advance(TimeSpan.FromSeconds(pausedSeconds));
            scheduler.Unschedule(1); // 集群对账每轮都会对暂停的任务再调用一次
            Assert.True(scheduler.Schedule(EverySecond));
            Assert.Equal(at.AddSeconds(expectedSecond), scheduler.EntryOf(1)!.First);
            await StopNowAsync(scheduler);
        }
    }

    /// <summary>暂停 60 秒后「同步」、再过 resumeAfter 秒恢复：同步之前错过的不补，从同步那一秒接着触发，逾期满 60 秒只补最后一次。0 秒即开启的任务同步后随即调度。</summary>
    [Theory]
    [InlineData(0, 60)]
    [InlineData(5, 60)]
    [InlineData(61, 121)]
    public async Task SyncRestartsFromTheCurrentSecond(int resumeAfter, int expectedSecond)
    {
        var (scheduler, time, entry, release) = NewBusy();
        using (scheduler)
        {
            release.SetResult();
            var at = time.GetUtcNow();
            Assert.Equal(at, await scheduler.FireAsync(EverySecond, entry, at));
            scheduler.Unschedule(1);
            time.Advance(TimeSpan.FromSeconds(60));
            scheduler.Rebuild(EverySecond);
            scheduler.Unschedule(1); // 「同步」随后对暂停的任务停止调度，不能丢掉刚记下的触发
            Assert.Null(scheduler.EntryOf(1));
            time.Advance(TimeSpan.FromSeconds(resumeAfter));
            Assert.True(scheduler.Schedule(EverySecond));
            Assert.Equal(at.AddSeconds(expectedSecond), scheduler.EntryOf(1)!.First);
            await StopNowAsync(scheduler);
        }
    }

    /// <summary>集群模式遇到忙锁：每 200 毫秒用同一计划时刻再认领（每秒的积压才追得平），已逾期的时间计入允许的迟到，取得后执行一次。</summary>
    [Fact]
    public async Task ClusterFireWaitsForTheBusyHandler()
    {
        var time = new ManualTime();
        var calls = 0;
        var redis = ScriptedRedis.Create("busy", "busy", "busy", "busy", "busy", "ok");
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("slow", (_, _) =>
        {
            Interlocked.Increment(ref calls);
            return Task.FromResult<string?>(null);
        })], time);
        scheduler.EnableCluster(new JobCluster(redis.Connection), (_, _) => Task.FromResult<JobDefinition?>(EverySecond), _ => Task.CompletedTask);
        var at = time.GetUtcNow();
        var firing = scheduler.FireAsync(EverySecond, null, at);
        var timer = 0;
        for (var round = 0; round < 5; round++)
        {
            (timer, _) = await time.WaitForPendingTimerAsync(timer, TestContext.Current.CancellationToken);
            Assert.False(firing.IsCompleted);
            time.Advance(TimeSpan.FromMilliseconds(200));
        }
        Assert.Equal(at, await firing.WaitAsync(Wait, TestContext.Current.CancellationToken));
        await WaitForAsync(() => Volatile.Read(ref calls) == 1);
        var seconds = at.ToUnixTimeSeconds();
        Assert.Equal([(seconds, 5L), (seconds, 5L), (seconds, 5L), (seconds, 5L), (seconds, 5L), (seconds, 6L)], redis.Claims());
        await StopNowAsync(scheduler);
        Assert.Equal(1, calls);
    }

    /// <summary>集群模式等待忙锁时暂停：不再认领；恢复后接着用原来的计划时刻认领。</summary>
    [Fact]
    public async Task ClusterFireStopsWaitingWhenPaused()
    {
        var time = new ManualTime();
        var redis = ScriptedRedis.Create("busy", "ok");
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("slow", (_, _) => Task.FromResult<string?>(null))], time);
        scheduler.EnableCluster(new JobCluster(redis.Connection), (_, _) => Task.FromResult<JobDefinition?>(EverySecond), _ => Task.CompletedTask);
        var fire = time.GetUtcNow().AddSeconds(1);
        Assert.True(scheduler.Schedule(EverySecond));
        var (timer, _) = await time.WaitForPendingTimerAsync(0, TestContext.Current.CancellationToken);
        time.Advance(TimeSpan.FromSeconds(1));
        await time.WaitForPendingTimerAsync(timer, TestContext.Current.CancellationToken);
        scheduler.Unschedule(1);
        time.Advance(TimeSpan.FromSeconds(10));
        Assert.Equal([(fire.ToUnixTimeSeconds(), 5L)], redis.Claims());

        Assert.True(scheduler.Schedule(EverySecond));
        Assert.Equal(fire, scheduler.EntryOf(1)!.First);
        await WaitForAsync(() => redis.Claims().Length > 1);
        Assert.Equal((fire.ToUnixTimeSeconds(), 15L), redis.Claims()[1]);
        await StopNowAsync(scheduler);
    }

    [Fact]
    public async Task ScheduleFiresAndUnschedule()
    {
        var calls = 0;
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("tick", (_, _) =>
        {
            Interlocked.Increment(ref calls);
            return Task.FromResult<string?>(null);
        })]);
        Assert.True(scheduler.Schedule(new JobDefinition(3, "tick", null, "* * * * * ?", 0, 0)));
        Assert.Equal([3L], scheduler.ScheduledIds());
        await WaitForAsync(() => Volatile.Read(ref calls) >= 1);
        scheduler.Unschedule(3);
        Assert.Empty(scheduler.ScheduledIds());
        Assert.False(scheduler.Schedule(new JobDefinition(4, "tick", null, "bad", 0, 0)), "表达式不正确时不应调度");
        // 没有下一次触发：不登记、不计为调度成功，并停止该任务原有的调度
        Assert.True(scheduler.Schedule(new JobDefinition(5, "tick", null, "* * * * * ?", 0, 0)));
        Assert.False(scheduler.Schedule(new JobDefinition(5, "tick", null, "0 0 0 1 1 ? 2000", 0, 0)));
        Assert.Empty(scheduler.ScheduledIds());
        await StopNowAsync(scheduler);
    }

    /// <summary>KnownIds 含只有排队中手动触发、不在调度中的任务（「同步」据此移出库里已没有的任务）。</summary>
    [Fact]
    public async Task KnownIdsIncludesQueuedOnlyAndDeduplicatesScheduledJobs()
    {
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("slow", async (_, _) =>
        {
            started.TrySetResult();
            await release.Task;
            return null;
        })]);
        scheduler.Schedule(new JobDefinition(1, "slow", null, "0 0 0 1 1 ? 2099", 0, 0));
        scheduler.Trigger(new JobDefinition(2, "slow", null, "", 0, 0)); // 占住处理器
        await started.Task.WaitAsync(Wait, TestContext.Current.CancellationToken);
        scheduler.Trigger(new JobDefinition(1, "slow", null, "", 0, 0)); // 同时在调度与排队中
        scheduler.Trigger(new JobDefinition(3, "slow", null, "", 0, 0)); // 只有排队、未调度
        await WaitForAsync(() => scheduler.PendingCount(3) == 1);
        Assert.Equal([1L, 3L], scheduler.KnownIds());
        scheduler.Remove(3);
        Assert.Equal([1L], scheduler.KnownIds());
        release.SetResult();
        await StopNowAsync(scheduler);
    }

    /// <summary>到点时计时所属的 entry 已被替换、暂停或删除：不执行；旧 entry 结束时不移出替换它的新 entry。</summary>
    [Fact]
    public async Task FireRequiresCurrentEntry()
    {
        var calls = 0;
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("h", (_, _) =>
        {
            Interlocked.Increment(ref calls);
            return Task.FromResult<string?>(null);
        })]);
        const string far = "0 0 0 1 1 ? 2099";
        scheduler.Schedule(new JobDefinition(1, "h", null, far, 0, 0));
        var old = scheduler.EntryOf(1);
        scheduler.Schedule(new JobDefinition(1, "h", "new", far, 0, 0));
        var replacement = scheduler.EntryOf(1);
        Assert.NotNull(old);
        Assert.NotNull(replacement);
        Assert.NotSame(old, replacement);
        Assert.Null(await scheduler.FireAsync(old.Definition, old, old.First)); // 已被替换的 entry 到点不应执行
        scheduler.Retire(old);
        Assert.Same(replacement, scheduler.EntryOf(1));
        Assert.Equal(replacement.First, await scheduler.FireAsync(replacement.Definition, replacement, replacement.First)); // 当前 entry 到点应执行
        await WaitForAsync(() => Volatile.Read(ref calls) == 1);
        scheduler.Unschedule(1);
        Assert.Null(await scheduler.FireAsync(replacement.Definition, replacement, replacement.First)); // 暂停后到点不应执行
        scheduler.Schedule(new JobDefinition(2, "h", null, far, 0, 0));
        var removed = scheduler.EntryOf(2);
        Assert.NotNull(removed);
        scheduler.Remove(2);
        Assert.Null(await scheduler.FireAsync(removed.Definition, removed, removed.First)); // 删除后到点不应执行
        scheduler.Retire(replacement);
        await Task.Delay(50, TestContext.Current.CancellationToken);
        Assert.Equal(1, Volatile.Read(ref calls));
        Assert.Empty(scheduler.ScheduledIds());
        await StopNowAsync(scheduler);
    }

    /// <summary>自然耗尽：最后一次触发后没有下一次，执行后移出调度。</summary>
    [Fact]
    public async Task ExhaustedScheduleIsRemoved()
    {
        var calls = 0;
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("h", (_, _) =>
        {
            Interlocked.Increment(ref calls);
            return Task.FromResult<string?>(null);
        })]);
        var at = DateTime.UtcNow.AddSeconds(2);
        var expression = $"{at.Second} {at.Minute} {at.Hour} {at.Day} {at.Month} ? {at.Year}"; // 指定到秒的唯一一次触发
        Assert.True(scheduler.Schedule(new JobDefinition(9, "h", null, expression, 0, 0)));
        await WaitForAsync(() => Volatile.Read(ref calls) == 1 && scheduler.ScheduledIds().Count == 0);
        await Task.Delay(100, TestContext.Current.CancellationToken);
        Assert.Equal(1, Volatile.Read(ref calls));
        await StopNowAsync(scheduler);
    }

    /// <summary>已耗尽、不再触发或表达式不正确的定义仍算一致，集群对账不会每轮重复调度；定义改变或停止调度后重新判断。</summary>
    [Fact]
    public async Task FinishedDefinitionStillMatches()
    {
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("h", (_, _) => Task.FromResult<string?>(null))]);
        var at = DateTime.UtcNow.AddSeconds(2);
        var exhausted = new JobDefinition(9, "h", null, $"{at.Second} {at.Minute} {at.Hour} {at.Day} {at.Month} ? {at.Year}", 0, 0);
        Assert.False(scheduler.Matches(exhausted));
        Assert.True(scheduler.Schedule(exhausted));
        Assert.True(scheduler.Matches(exhausted));
        await WaitForAsync(() => scheduler.ScheduledIds().Count == 0);
        Assert.True(scheduler.Matches(exhausted));
        Assert.False(scheduler.Matches(exhausted with { RetryCount = 1 }));
        scheduler.Unschedule(9);
        Assert.False(scheduler.Matches(exhausted));

        foreach (var expression in new[] { "0 0 0 1 1 ? 2000", "bad" })
        {
            var invalid = new JobDefinition(10, "h", null, expression, 0, 0);
            Assert.False(scheduler.Schedule(invalid));
            Assert.True(scheduler.Matches(invalid));
        }
        await StopNowAsync(scheduler);
    }

    /// <summary>集群对账有时限：数据库一直不返回时本轮取消，下一轮照常执行。</summary>
    [Fact]
    public async Task ClusterRefreshIsBoundedAndRetried()
    {
        using var scheduler = NewScheduler(new FakeLogs());
        var rounds = 0;
        // 只对账，不触发任务，用不到 Redis
        scheduler.EnableCluster(new JobCluster(null!), (_, _) => Task.FromResult<JobDefinition?>(null), token =>
        {
            Interlocked.Increment(ref rounds);
            return Task.Delay(Timeout.Infinite, token);
        });
        await WaitForAsync(() => Volatile.Read(ref rounds) >= 2);
        await StopNowAsync(scheduler);
    }

    /// <summary>认领到的触发按库里的最新定义执行；任务已删除或暂停、处理器已改、新表达式不在这一时刻触发时不执行。手动触发保持点击时的定义。</summary>
    [Fact]
    public void ClusterResolvesTheClaimedFireToTheLatestDefinition()
    {
        using var scheduler = NewScheduler(new FakeLogs());
        var fire = new DateTimeOffset(2026, 1, 1, 0, 0, 0, TimeSpan.Zero);
        var claimed = new JobDefinition(1, "h", "old", "0 * * * * ?", 0, 0);
        var changed = claimed with { HandlerParam = "new", RetryCount = 2 };
        var hourly = changed with { CronExpression = "0 0 * * * ?" };
        Assert.Equal(claimed, scheduler.Resolve(claimed, claimed, fire));
        Assert.Equal(changed, scheduler.Resolve(claimed, changed, fire));
        Assert.Equal(hourly, scheduler.Resolve(claimed, hourly, fire));
        Assert.Null(scheduler.Resolve(claimed, hourly, fire.AddMinutes(1)));
        Assert.Null(scheduler.Resolve(claimed, changed with { HandlerName = "other" }, fire));
        Assert.Null(scheduler.Resolve(claimed, null, fire));

        Assert.Equal(claimed, scheduler.Resolve(claimed, changed, null));
        Assert.Null(scheduler.Resolve(claimed, null, null));
    }

    /// <summary>删除取消排队中、尚未开始的手动触发；暂停不取消；正在执行的不受影响。</summary>
    [Fact]
    public async Task RemoveCancelsQueuedTriggers()
    {
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var logs = new FakeLogs();
        using var scheduler = NewScheduler(logs, [Handler("slow", async (_, _) =>
        {
            started.TrySetResult();
            await release.Task;
            return null;
        })]);
        scheduler.Trigger(new JobDefinition(1, "slow", null, "", 0, 0)); // 占住处理器
        await started.Task.WaitAsync(Wait, TestContext.Current.CancellationToken);
        scheduler.Trigger(new JobDefinition(2, "slow", null, "", 0, 0)); // 排队，随后删除
        scheduler.Trigger(new JobDefinition(2, "slow", null, "", 0, 0));
        scheduler.Trigger(new JobDefinition(3, "slow", null, "", 0, 0)); // 排队，随后暂停
        await WaitForAsync(() => scheduler.PendingCount(2) == 2 && scheduler.PendingCount(3) == 1);
        scheduler.Remove(2);
        scheduler.Remove(1); // 正在执行：不受影响
        scheduler.Unschedule(3);
        Assert.Equal(0, scheduler.PendingCount(2));
        release.SetResult();
        await WaitForAsync(() => logs.Snapshot() is { Length: 2 } records && records[0].Ended && records[1].Ended);
        await Task.Delay(100, TestContext.Current.CancellationToken);
        var snapshot = logs.Snapshot();
        Assert.Equal(2, snapshot.Length);
        Assert.Equal([1L, 3L], snapshot.Select(record => record.JobId));
        Assert.True(snapshot[0].Success);
        Assert.Equal(0, scheduler.PendingCount(3));
        await StopNowAsync(scheduler);
    }

    [Fact]
    public async Task RootCauseMessageUsesInnermostException()
    {
        var error = new InvalidOperationException("外层", new InvalidOperationException("中间", new InvalidOperationException("根因")));
        Assert.Equal("根因", JobScheduler.RootCauseMessage(error));
        Assert.Equal("单层", JobScheduler.RootCauseMessage(new InvalidOperationException("单层")));
        var logs = new FakeLogs();
        using var scheduler = NewScheduler(logs, [Handler("wrap", (_, _) => throw error)]);
        scheduler.Trigger(new JobDefinition(1, "wrap", null, "", 0, 0));
        await WaitForAsync(() => logs.Snapshot() is { Length: 1 } records && records[0].Ended);
        var record = logs.Snapshot()[0];
        Assert.False(record.Success);
        Assert.Equal("根因", record.Result);
        await StopNowAsync(scheduler);
    }

    [Fact]
    public async Task StopCancelsUnresponsiveHandler()
    {
        var block = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("stuck", async (_, _) =>
        {
            started.TrySetResult();
            await block.Task;
            return null;
        })], stopGrace: TimeSpan.FromMilliseconds(200));
        scheduler.Trigger(new JobDefinition(1, "stuck", null, "", 0, 0));
        await started.Task.WaitAsync(Wait, TestContext.Current.CancellationToken);
        using var expiry = new CancellationTokenSource(TimeSpan.FromMilliseconds(100));
        Assert.False(await scheduler.StopAsync(expiry.Token), "处理器不结束时 StopAsync 应到期返回 false");
        Assert.False(scheduler.Schedule(new JobDefinition(2, "stuck", null, "* * * * * ?", 0, 0)), "停止后不应再调度");
        block.SetResult();
    }

    /// <summary>停止到期取消处理器的令牌：响应取消的处理器结束后，执行日志照常写入失败结果，不留在 RUNNING。</summary>
    [Fact]
    public async Task StopRecordsResultAfterCancel()
    {
        var logs = new FakeLogs();
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var scheduler = NewScheduler(logs, [Handler("cooperative", async (_, token) =>
        {
            started.TrySetResult();
            await Task.Delay(Timeout.Infinite, token);
            return null;
        })]);
        scheduler.Trigger(new JobDefinition(1, "cooperative", null, "", 0, 0));
        await started.Task.WaitAsync(Wait, TestContext.Current.CancellationToken);
        using var expiry = new CancellationTokenSource(TimeSpan.FromMilliseconds(100));
        var begin = DateTime.UtcNow;
        Assert.False(await scheduler.StopAsync(expiry.Token), "到期取消时 StopAsync 应返回 false");
        Assert.True(DateTime.UtcNow - begin < TimeSpan.FromSeconds(1), "处理器响应取消后应立即返回");
        var records = logs.Snapshot();
        Assert.Single(records);
        Assert.True(records[0].Ended);
        Assert.False(records[0].Success);
        Assert.Equal(new TaskCanceledException().Message, records[0].Result);
    }

    /// <summary>不响应取消的处理器：StopAsync 至多再等 StopGrace。</summary>
    [Fact]
    public async Task StopGraceIsBounded()
    {
        var block = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("stuck", async (_, _) =>
        {
            started.TrySetResult();
            await block.Task;
            return null;
        })], stopGrace: TimeSpan.FromMilliseconds(400));
        scheduler.Trigger(new JobDefinition(1, "stuck", null, "", 0, 0));
        await started.Task.WaitAsync(Wait, TestContext.Current.CancellationToken);
        using var expiry = new CancellationTokenSource(TimeSpan.FromMilliseconds(100));
        var begin = DateTime.UtcNow;
        await scheduler.StopAsync(expiry.Token);
        var elapsed = DateTime.UtcNow - begin;
        Assert.InRange(elapsed, TimeSpan.FromMilliseconds(400), TimeSpan.FromMilliseconds(500) + TimeSpan.FromSeconds(2));
        block.SetResult();
    }

    /// <summary>停机总期限：StopAsync 返回时取消执行日志的令牌，之后才结束的处理器不再写库（结果留在 RUNNING）。</summary>
    [Fact]
    public async Task StopCancelsLateLogWrite()
    {
        var logs = new FakeLogs();
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var finished = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var scheduler = NewScheduler(logs, [Handler("stuck", async (_, _) =>
        {
            started.TrySetResult();
            await release.Task;
            finished.TrySetResult();
            return null;
        })], stopGrace: TimeSpan.FromMilliseconds(100));
        scheduler.Trigger(new JobDefinition(1, "stuck", null, "", 0, 0));
        await started.Task.WaitAsync(Wait, TestContext.Current.CancellationToken);
        using var expiry = new CancellationTokenSource(TimeSpan.FromMilliseconds(50));
        Assert.False(await scheduler.StopAsync(expiry.Token));
        release.SetResult();
        await finished.Task.WaitAsync(Wait, TestContext.Current.CancellationToken);
        await Task.Delay(200, TestContext.Current.CancellationToken);
        var records = logs.Snapshot();
        Assert.Single(records);
        Assert.False(records[0].Ended, "StopAsync 返回之后不应再写执行日志");
    }

    /// <summary>停止开始后不再开始新的尝试：到点或出队之后、写日志之前停止的同样不执行，也不写日志。</summary>
    [Fact]
    public async Task StopSkipsAttemptNotStarted()
    {
        var logs = new FakeLogs();
        var calls = 0;
        using var scheduler = NewScheduler(logs, [Handler("h", (_, _) =>
        {
            Interlocked.Increment(ref calls);
            return Task.FromResult<string?>(null);
        })]);
        await StopNowAsync(scheduler);
        await scheduler.ExecuteAsync(new JobDefinition(1, "h", null, "", 0, 0), 0, 0);
        Assert.Equal(0, calls);
        Assert.Empty(logs.Snapshot());
    }

    /// <summary>写日志期间停止到期（处理器的令牌已取消）：不再开始处理器，在宽限期内照常记失败结果。</summary>
    [Fact]
    public async Task StopDeadlineDuringLogCreateSkipsHandler()
    {
        var logs = new GatedLogs();
        var calls = 0;
        using var scheduler = NewScheduler(logs, [Handler("h", (_, _) =>
        {
            Interlocked.Increment(ref calls);
            return Task.FromResult<string?>(null);
        })]);
        scheduler.Trigger(new JobDefinition(1, "h", null, "", 0, 0));
        await logs.Entered.Task.WaitAsync(Wait, TestContext.Current.CancellationToken);
        using var expiry = new CancellationTokenSource(TimeSpan.FromMilliseconds(50));
        var stopping = scheduler.StopAsync(expiry.Token);
        await WaitForAsync(() => scheduler.HandlerToken.IsCancellationRequested);
        logs.Gate.SetResult();
        Assert.False(await stopping, "到期取消时 StopAsync 应返回 false");
        var records = logs.Snapshot();
        Assert.Equal(0, calls);
        Assert.Single(records);
        Assert.True(records[0].Ended);
        Assert.False(records[0].Success);
        Assert.Equal(new OperationCanceledException().Message, records[0].Result);
    }

    [Fact]
    public async Task StopCancelsRetryWait()
    {
        var logs = new FakeLogs();
        using var scheduler = NewScheduler(logs);
        await FireAsync(scheduler, new JobDefinition(1, "missing", null, "", 3, 60_000));
        await WaitForAsync(() => logs.Snapshot() is { Length: 1 } records && records[0].Ended);
        using var expiry = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        Assert.True(await scheduler.StopAsync(expiry.Token), "重试等待应随停止结束");
        await Task.Delay(50, TestContext.Current.CancellationToken);
        Assert.Single(logs.Snapshot());
    }

    /// <summary>
    /// ScheduleFirst：一次性任务的唯一触发时刻在写库期间已过，按传入的第一次触发立即执行一次后移出调度（Quartz Cron 触发器默认 misfire 策略
    /// FIRE_ONCE_NOW）；Schedule 从当前时刻起算则不会再触发、不登记。
    /// </summary>
    [Fact]
    public async Task ScheduleFirstFiresPassedLastTime()
    {
        var calls = 0;
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("h", (_, _) =>
        {
            Interlocked.Increment(ref calls);
            return Task.FromResult<string?>(null);
        })]);
        var at = DateTimeOffset.UtcNow.AddSeconds(1);
        at = new DateTimeOffset(at.Year, at.Month, at.Day, at.Hour, at.Minute, at.Second, TimeSpan.Zero);
        var definition = new JobDefinition(7, "h", null, $"{at.Second} {at.Minute} {at.Hour} {at.Day} {at.Month} ? {at.Year}", 0, 0);
        var first = new CronExpression(definition.CronExpression, TimeZoneInfo.Utc).GetNextValidTimeAfter(DateTimeOffset.UtcNow); // 写库之前算出
        Assert.Equal(at, first);
        await Task.Delay(at - DateTimeOffset.UtcNow + TimeSpan.FromMilliseconds(200), TestContext.Current.CancellationToken); // 写库期间这一时刻已过
        Assert.False(scheduler.Schedule(definition), "从当前时刻起算已没有触发，Schedule 不应登记");
        Assert.True(scheduler.ScheduleFirst(definition, first!.Value), "按写库前算好的第一次触发应在调度中");
        await WaitForAsync(() => Volatile.Read(ref calls) == 1 && scheduler.ScheduledIds().Count == 0);
        await Task.Delay(100, TestContext.Current.CancellationToken);
        Assert.Equal(1, Volatile.Read(ref calls));
        // 表达式不能解析时同 Schedule：不登记
        Assert.False(scheduler.ScheduleFirst(new JobDefinition(8, "h", null, "bad", 0, 0), first.Value));
        await StopNowAsync(scheduler);
    }

    /// <summary>ScheduleFirst 的第一次触发未过时按它触发，之后从触发时刻继续按 Cron 计算。</summary>
    [Fact]
    public async Task ScheduleFirstThenFollowsCron()
    {
        var calls = 0;
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("h", (_, _) =>
        {
            Interlocked.Increment(ref calls);
            return Task.FromResult<string?>(null);
        })]);
        Assert.True(scheduler.ScheduleFirst(new JobDefinition(1, "h", null, "* * * * * ?", 0, 0), DateTimeOffset.UtcNow.AddSeconds(-1)));
        await WaitForAsync(() => Volatile.Read(ref calls) >= 2);
        await StopNowAsync(scheduler);
    }

    /// <summary>
    /// Standby：不等待正在执行的处理器即返回；此后不再触发、不再登记调度、「执行一次」不排队，正在执行的处理器继续，随后的 StopAsync 等它结束。
    /// </summary>
    [Fact]
    public async Task StandbyStopsFiringWithoutWaiting()
    {
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var calls = 0;
        var logs = new FakeLogs();
        using var scheduler = NewScheduler(logs,
        [
            Handler("slow", async (_, _) =>
            {
                started.TrySetResult();
                await release.Task;
                return "done";
            }),
            Handler("tick", (_, _) =>
            {
                Interlocked.Increment(ref calls);
                return Task.FromResult<string?>(null);
            }),
        ]);
        scheduler.Trigger(new JobDefinition(1, "slow", null, "", 0, 0));
        await started.Task.WaitAsync(Wait, TestContext.Current.CancellationToken);
        Assert.True(scheduler.Schedule(new JobDefinition(2, "tick", null, "* * * * * ?", 0, 0)));
        await WaitForAsync(() => Volatile.Read(ref calls) >= 1);
        await Task.Run(scheduler.Standby, TestContext.Current.CancellationToken).WaitAsync(TimeSpan.FromSeconds(2), TestContext.Current.CancellationToken);
        scheduler.Standby(); // 可重复调用
        var afterStandby = Volatile.Read(ref calls);
        Assert.Empty(scheduler.ScheduledIds());
        Assert.False(scheduler.Schedule(new JobDefinition(3, "tick", null, "* * * * * ?", 0, 0)));
        Assert.False(scheduler.ScheduleFirst(new JobDefinition(3, "tick", null, "* * * * * ?", 0, 0), DateTimeOffset.UtcNow));
        scheduler.Trigger(new JobDefinition(2, "tick", null, "", 0, 0));
        await Task.Delay(1500, TestContext.Current.CancellationToken);
        Assert.Equal(afterStandby, Volatile.Read(ref calls));
        using var expiry = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var stopped = scheduler.StopAsync(expiry.Token);
        await Task.Delay(200, TestContext.Current.CancellationToken);
        Assert.False(stopped.IsCompleted, "StopAsync 应等正在执行的处理器");
        release.SetResult();
        Assert.True(await stopped, "处理器结束后 StopAsync 应返回 true");
        var slow = logs.Snapshot().Single(record => record.JobId == 1);
        Assert.Equal("done", slow.Result);
    }

    /// <summary>
    /// 手动时钟：第一次触发按 Cron 算出，计时分片（一次最长等 6 小时）跨片后到点才执行，之后从触发时刻起算下一次。
    /// </summary>
    [Fact]
    public async Task TimerChunksAcrossLongWaitAndFollowsCron()
    {
        var time = new ManualTime();
        var calls = 0;
        using var scheduler = NewScheduler(new FakeLogs(), [Handler("daily", (_, _) =>
        {
            Interlocked.Increment(ref calls);
            return Task.FromResult<string?>(null);
        })], time);
        // 手动时钟从 2026-12-15T00:00:00Z 起，每天 13:00 触发：第一次等 13 小时，分 6 小时、6 小时、1 小时三片
        Assert.True(scheduler.Schedule(new JobDefinition(1, "daily", null, "0 0 13 * * ?", 0, 0)));
        var (first, firstDue) = await time.WaitForPendingTimerAsync(0, TestContext.Current.CancellationToken);
        Assert.Equal(TimeSpan.FromHours(6), firstDue);
        time.Advance(TimeSpan.FromHours(6));
        var (second, secondDue) = await time.WaitForPendingTimerAsync(first, TestContext.Current.CancellationToken);
        Assert.Equal(TimeSpan.FromHours(12), secondDue);
        time.Advance(TimeSpan.FromHours(6));
        var (third, thirdDue) = await time.WaitForPendingTimerAsync(second, TestContext.Current.CancellationToken);
        Assert.Equal(TimeSpan.FromHours(13), thirdDue);
        Assert.Equal(0, Volatile.Read(ref calls));
        time.Advance(TimeSpan.FromHours(1));
        await WaitForAsync(() => Volatile.Read(ref calls) == 1);
        // 之后从 13:00 起算下一次：第二天 13:00，相隔 24 小时，同样分片
        var (_, nextDue) = await time.WaitForPendingTimerAsync(third, TestContext.Current.CancellationToken);
        Assert.Equal(TimeSpan.FromHours(19), nextDue);
        scheduler.Unschedule(1);
        await StopNowAsync(scheduler);
    }
}

/// <summary>按给定顺序答复认领的 Redis，用完后答复 duplicate，并记下每次认领的计划时刻与允许的迟到秒数；续租与释放一律成功。DispatchProxy 要求可派生的公开类型。</summary>
public class ScriptedRedis : DispatchProxy
{
    private readonly ConcurrentQueue<string> _replies = new();
    private readonly ConcurrentQueue<(long Fire, long Window)> _claims = new();
    private IDatabase? _database;

    public IConnectionMultiplexer Connection => (IConnectionMultiplexer)(object)this;

    public (long Fire, long Window)[] Claims() => ((ScriptedRedis)_database!)._claims.ToArray();

    public static ScriptedRedis Create(params string[] replies)
    {
        var connection = (ScriptedRedis)Create<IConnectionMultiplexer, ScriptedRedis>();
        connection._database = Create<IDatabase, ScriptedRedis>();
        foreach (var reply in replies)
        {
            ((ScriptedRedis)connection._database)._replies.Enqueue(reply);
        }
        return connection;
    }

    protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
    {
        if (targetMethod?.Name == nameof(IConnectionMultiplexer.GetDatabase))
        {
            return _database;
        }
        if (args is not [string, RedisKey[] keys, RedisValue[] values, ..])
        {
            throw new NotSupportedException(targetMethod?.Name);
        }
        if (keys.Length != 2)
        {
            return Task.FromResult(RedisResult.Create((RedisValue)1));
        }
        _claims.Enqueue(((long)values[0], (long)values[3]));
        return Task.FromResult(RedisResult.Create((RedisValue)(_replies.TryDequeue(out var reply) ? reply : "duplicate")));
    }
}
