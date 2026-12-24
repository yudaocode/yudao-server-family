using System.Collections.Concurrent;
using System.Diagnostics;
using System.Reflection;
using Microsoft.Extensions.Logging.Abstractions;
using StackExchange.Redis;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Db;
using Yudao.Framework.Job;
using Yudao.Framework.Tenant;
using Yudao.Module.Infra.Dal;
using Yudao.Module.Infra.Enums;
using Yudao.Module.Infra.Job;

namespace Yudao.IntegrationTests;

/// <summary>集群调度在独立 Redis 与真库上的认领、时钟窗口、失锁所有权，以及跨实例的同名任务。</summary>
public sealed class JobClusterTests(ServerFixture fixture)
{
    [Fact]
    public async Task BusyFireStaysClaimableAndLostOwnerCannotReleaseANewerLease()
    {
        var db = fixture.Redis.GetDatabase();
        var job = NewJob();
        var prefix = "job:{" + job.HandlerName + "}:";
        var fire = DateTimeOffset.UtcNow.AddSeconds(-1);
        try
        {
            await using (var manual = new JobLease(db, job, Http.Ct))
            {
                Assert.Equal("ok", await manual.ClaimAsync(null));
                Assert.False(await db.KeyExistsAsync(prefix + "1:last"));
                await using var scheduled = new JobLease(db, job, Http.Ct);
                Assert.Equal("busy", await scheduled.ClaimAsync(fire));
                Assert.False(await db.KeyExistsAsync(prefix + "1:last"));
                Assert.True(await manual.RenewAsync());
                await db.StringSetAsync(prefix + "lock", "other", TimeSpan.FromSeconds(30));
                Assert.False(await manual.RenewAsync());
                Assert.True(manual.Token.IsCancellationRequested);
            }
            Assert.Equal("other", (string?)await db.StringGetAsync(prefix + "lock"));
            await db.KeyDeleteAsync(prefix + "lock");
            await using (var next = new JobLease(db, job, Http.Ct))
            {
                Assert.Equal("ok", await next.ClaimAsync(fire, TimeSpan.FromSeconds(30)));
            }
            await using var late = new JobLease(db, job, Http.Ct);
            Assert.Equal("duplicate", await late.ClaimAsync(fire, TimeSpan.FromSeconds(30)));
        }
        finally
        {
            await DeleteKeysAsync(db, job);
        }
    }

    /// <summary>本机时钟快于 Redis：窗口内等到 Redis 到点再认领，等待时不持锁、不记计划；超出窗口返回 early，过期返回 late，都不留键。</summary>
    [Fact]
    public async Task EarlyFireWaitsForRedisClockWithinWindow()
    {
        var db = fixture.Redis.GetDatabase();
        var job = NewJob();
        var prefix = "job:{" + job.HandlerName + "}:";
        try
        {
            var now = await RedisNowAsync();
            await using (var early = new JobLease(db, job, Http.Ct))
            {
                Assert.Equal("early", await early.ClaimInWindowAsync(now.AddSeconds(60), TimeSpan.Zero, Http.Ct));
            }
            await using (var late = new JobLease(db, job, Http.Ct))
            {
                Assert.Equal("late", await late.ClaimInWindowAsync(now.AddSeconds(-60), TimeSpan.Zero, Http.Ct));
            }
            Assert.False(await db.KeyExistsAsync([prefix + "lock", prefix + "1:last"]) > 0);

            var fire = DateTimeOffset.FromUnixTimeSeconds((await RedisNowAsync()).ToUnixTimeSeconds() + 3);
            await using var lease = new JobLease(db, job, Http.Ct);
            var claiming = lease.ClaimInWindowAsync(fire, TimeSpan.Zero, Http.Ct);
            await Task.Delay(500, Http.Ct);
            Assert.False(claiming.IsCompleted);
            Assert.False(await db.KeyExistsAsync([prefix + "lock", prefix + "1:last"]) > 0);
            Assert.Equal("ok", await claiming);
            Assert.True(await RedisNowAsync() >= fire);
            Assert.Equal(fire.ToUnixTimeSeconds(), (long)await db.StringGetAsync(prefix + "1:last"));
        }
        finally
        {
            await DeleteKeysAsync(db, job);
        }
    }

    /// <summary>认领脚本已执行而应答丢失：按令牌释放，不让锁留到 30 秒后过期；锁归别人时不动。</summary>
    [Fact]
    public async Task UnknownClaimReleasesOnlyItsOwnLock()
    {
        var db = fixture.Redis.GetDatabase();
        var job = NewJob();
        var key = "job:{" + job.HandlerName + "}:lock";
        try
        {
            await using (var lease = new JobLease(LostReplyRedis.Wrap(db), job, Http.Ct))
            {
                await Assert.ThrowsAsync<RedisTimeoutException>(() => lease.ClaimAsync(null));
                Assert.True(await db.KeyExistsAsync(key));
            }
            Assert.False(await db.KeyExistsAsync(key));

            await db.StringSetAsync(key, "other", TimeSpan.FromSeconds(30));
            await using (var lease = new JobLease(LostReplyRedis.Wrap(db), job, Http.Ct))
            {
                await Assert.ThrowsAsync<RedisTimeoutException>(() => lease.ClaimAsync(null));
            }
            Assert.Equal("other", (string?)await db.StringGetAsync(key));
        }
        finally
        {
            await DeleteKeysAsync(db, job);
        }
    }

    /// <summary>集群模式下多个实例同时创建同名任务，只有一个成功，其余按处理器重复报错。</summary>
    [Fact]
    public async Task ConcurrentCreateAcrossInstancesKeepsHandlerUnique()
    {
        var handlers = Enumerable.Range(0, 5).Select(_ => "it" + Guid.NewGuid().ToString("N")).ToArray();
        var nodes = Enumerable.Range(0, 4).Select(_ => new Node(fixture, handlers)).ToArray();
        try
        {
            foreach (var handler in handlers)
            {
                using var start = new ManualResetEventSlim();
                var creating = nodes.Select(node => Task.Run(async () =>
                {
                    start.Wait(Http.Ct);
                    try
                    {
                        await node.Service.CreateJobAsync(null, Request(handler), Http.Ct);
                        return 0;
                    }
                    catch (ServiceException error)
                    {
                        return error.Code;
                    }
                }, Http.Ct)).ToArray();
                start.Set();
                var codes = await Task.WhenAll(creating);
                Assert.Equal([0, .. Enumerable.Repeat(ErrorCodeConstants.JobHandlerExists.Code, nodes.Length - 1)], codes.Order());
                Assert.Equal(1, await CountAsync(handler));
            }
        }
        finally
        {
            await DisposeAsync(nodes, handlers);
        }
    }

    /// <summary>库里已有一行同名处理器时报重复，已有多行时同 Java selectOne 按系统异常，都不写库。</summary>
    [Fact]
    public async Task CreateWithDuplicatedHandlerRowsIsSystemError()
    {
        string[] handlers = ["it" + Guid.NewGuid().ToString("N")];
        Node[] nodes = [new(fixture, handlers)];
        try
        {
            await nodes[0].Service.CreateJobAsync(null, Request(handlers[0]), Http.Ct);
            await Assert.ThrowsAsync<ServiceException>(() => nodes[0].Service.CreateJobAsync(null, Request(handlers[0]), Http.Ct));
            await fixture.Db.Create().InsertAsync(new JobDO
            {
                Name = "重复行",
                Status = JobStatus.Stop,
                HandlerName = handlers[0],
                CronExpression = "0 0 0 1 1 ? 2099",
            }, fixture.Clock.Now(), null);
            await Assert.ThrowsAsync<InvalidOperationException>(() => nodes[0].Service.CreateJobAsync(null, Request(handlers[0]), Http.Ct));
            Assert.Equal(2, await CountAsync(handlers[0]));
        }
        finally
        {
            await DisposeAsync(nodes, handlers);
        }
    }

    /// <summary>两个实例各把一个任务改成同一处理器名，只有一个成功。</summary>
    [Fact]
    public async Task ConcurrentRenameAcrossInstancesKeepsHandlerUnique()
    {
        string[] handlers = [.. Enumerable.Range(0, 3).Select(_ => "it" + Guid.NewGuid().ToString("N"))];
        Node[] nodes = [new(fixture, handlers), new(fixture, handlers)];
        try
        {
            var ids = new[]
            {
                await nodes[0].Service.CreateJobAsync(null, Request(handlers[0]), Http.Ct),
                await nodes[1].Service.CreateJobAsync(null, Request(handlers[1]), Http.Ct),
            };
            var renaming = nodes.Select((node, i) => Task.Run(async () =>
            {
                var request = Request(handlers[2]);
                request.Id = ids[i];
                try
                {
                    await node.Service.UpdateJobAsync(null, request, Http.Ct);
                    return 0;
                }
                catch (ServiceException error)
                {
                    return error.Code;
                }
            }, Http.Ct)).ToArray();
            Assert.Equal([0, ErrorCodeConstants.JobHandlerExists.Code], (await Task.WhenAll(renaming)).Order());
            Assert.Equal(1, await CountAsync(handlers[2]));
        }
        finally
        {
            await DisposeAsync(nodes, handlers);
        }
    }

    /// <summary>其它实例一直持有同名锁：等待有上限，报错且不写库，之后可以正常创建。</summary>
    [Fact]
    public async Task HandlerLockWaitIsBounded()
    {
        string[] handlers = ["it" + Guid.NewGuid().ToString("N")];
        Node[] nodes = [new(fixture, handlers)];
        try
        {
            await DbNamedLock.InLockedTransactionAsync(fixture.Db, "infra_job:" + handlers[0], JobService.HandlerLockRow, async _ =>
            {
                var started = Stopwatch.GetTimestamp();
                await Assert.ThrowsAnyAsync<TimeoutException>(() => nodes[0].Service.CreateJobAsync(null, Request(handlers[0]), Http.Ct));
                Assert.InRange(Stopwatch.GetElapsedTime(started), TimeSpan.FromSeconds(4), TimeSpan.FromSeconds(15));
                return true;
            }, () => new InvalidOperationException("锁应当空闲"));
            Assert.Equal(0, await CountAsync(handlers[0]));
            await nodes[0].Service.CreateJobAsync(null, Request(handlers[0]), Http.Ct);
            Assert.Equal(1, await CountAsync(handlers[0]));
        }
        finally
        {
            await DisposeAsync(nodes, handlers);
        }
    }

    /// <summary>
    /// 到点时处理器仍在执行：各实例都不持锁等待、不记计划，结束后只有一个实例补上，等待时间超过 5 秒的时钟窗口也不放弃；等待期间任务已暂停时不执行。
    /// </summary>
    [Fact]
    public async Task OverlappingFireRunsOnceAcrossInstances()
    {
        string[] handlers = ["it" + Guid.NewGuid().ToString("N")];
        Node[] nodes = [new(fixture, handlers), new(fixture, handlers)];
        var db = fixture.Redis.GetDatabase();
        var key = "job:{" + handlers[0] + "}:";
        try
        {
            var request = Request(handlers[0]);
            var id = await nodes[0].Service.CreateJobAsync(null, request, Http.Ct);
            var job = new JobDefinition(id, handlers[0], null, request.CronExpression!, 0, 0);
            var planned = DateTimeOffset.FromUnixTimeSeconds((await RedisNowAsync()).ToUnixTimeSeconds() - 20);

            await FireWhileBusyAsync(planned);
            Assert.Equal(1, nodes.Sum(node => node.Params.Count));

            await nodes[0].Service.UpdateJobStatusAsync(null, id, JobStatus.Stop, Http.Ct);
            await FireWhileBusyAsync(planned.AddSeconds(1));
            Assert.Equal(1, nodes.Sum(node => node.Params.Count));

            async Task FireWhileBusyAsync(DateTimeOffset fire)
            {
                await db.StringSetAsync(key + "lock", "other", TimeSpan.FromSeconds(30));
                var last = (string?)await db.StringGetAsync(key + id + ":last");
                var firing = nodes.Select(node => node.Scheduler.FireAsync(job, null, fire)).ToArray();
                await Task.Delay(1500, Http.Ct);
                Assert.All(firing, task => Assert.False(task.IsCompleted));
                Assert.Equal(last, (string?)await db.StringGetAsync(key + id + ":last"));
                await db.KeyDeleteAsync(key + "lock");
                Assert.All(await Task.WhenAll(firing), result => Assert.Equal(fire, result));
                Assert.Equal(fire.ToUnixTimeSeconds(), (long)await db.StringGetAsync(key + id + ":last"));
                await Task.Delay(1000, Http.Ct);
            }
        }
        finally
        {
            await DisposeAsync(nodes, handlers);
        }
    }

    /// <summary>修改提交后还没有同步的实例先认领到触发：按新参数执行一次，其它实例不再执行同一时刻。</summary>
    [Fact]
    public async Task StaleInstanceRunsTheUpdatedDefinitionOnce()
    {
        string[] handlers = ["it" + Guid.NewGuid().ToString("N")];
        Node[] nodes = [new(fixture, handlers), new(fixture, handlers)];
        try
        {
            var request = Request(handlers[0]);
            request.HandlerParam = "old";
            var id = await nodes[0].Service.CreateJobAsync(null, request, Http.Ct);
            var stale = new JobDefinition(id, handlers[0], "old", request.CronExpression!, 0, 0);
            request.Id = id;
            request.HandlerParam = "new";
            await nodes[0].Service.UpdateJobAsync(null, request, Http.Ct);

            var planned = DateTimeOffset.FromUnixTimeSeconds((await RedisNowAsync()).ToUnixTimeSeconds());
            Assert.Equal(planned, await nodes[1].Scheduler.FireAsync(stale, null, planned));
            var started = Stopwatch.GetTimestamp();
            while (nodes[1].Params.IsEmpty && Stopwatch.GetElapsedTime(started) < TimeSpan.FromSeconds(30))
            {
                await Task.Delay(50, Http.Ct);
            }
            Assert.Equal("new", Assert.Single(nodes[1].Params));

            Assert.Equal(planned, await nodes[0].Scheduler.FireAsync(stale with { HandlerParam = "new" }, null, planned));
            await Task.Delay(1000, Http.Ct);
            Assert.Empty(nodes[0].Params);
        }
        finally
        {
            await DisposeAsync(nodes, handlers);
        }
    }

    /// <summary>
    /// 修改时不传 handlerParam：库里保留原参数、手动触发照用，Cron 执行读到 null；其它实例重建调度、暂停后恢复都不变，「同步」后改用库里的参数。
    /// </summary>
    [Fact]
    public async Task UpdateWithoutParamFiresWithNullUntilSync()
    {
        string[] handlers = ["it" + Guid.NewGuid().ToString("N")];
        Node[] nodes = [new(fixture, handlers), new(fixture, handlers)];
        try
        {
            var request = Request(handlers[0]);
            request.HandlerParam = "old";
            var id = await nodes[0].Service.CreateJobAsync(null, request, Http.Ct);
            request.Id = id;
            request.HandlerParam = null;
            await nodes[0].Service.UpdateJobAsync(null, request, Http.Ct);
            Assert.Equal("old", (await nodes[0].Service.GetJobAsync(id))!.HandlerParam);

            var fired = new JobDefinition(id, handlers[0], null, request.CronExpression!, 0, 0);
            Assert.True(nodes[0].Scheduler.Matches(fired));
            await nodes[1].Service.RefreshAsync(Http.Ct);
            Assert.True(nodes[1].Scheduler.Matches(fired));
            await nodes[1].Service.UpdateJobStatusAsync(null, id, JobStatus.Stop, Http.Ct);
            await nodes[1].Service.UpdateJobStatusAsync(null, id, JobStatus.Normal, Http.Ct);
            Assert.True(nodes[1].Scheduler.Matches(fired));

            var planned = DateTimeOffset.FromUnixTimeSeconds((await RedisNowAsync()).ToUnixTimeSeconds());
            Assert.Equal(planned, await nodes[1].Scheduler.FireAsync(fired, null, planned));
            Assert.Null(await FirstParamAsync(nodes[1]));
            await nodes[0].Service.TriggerJobAsync(id, Http.Ct);
            Assert.Equal("old", await FirstParamAsync(nodes[0]));

            await nodes[0].Service.SyncJobAsync(Http.Ct);
            await nodes[1].Service.RefreshAsync(Http.Ct);
            Assert.All(nodes, node => Assert.True(node.Scheduler.Matches(fired with { HandlerParam = "old" })));

            // 再次清空后传入新参数，Cron 执行改用新参数
            await nodes[0].Service.UpdateJobAsync(null, request, Http.Ct);
            request.HandlerParam = "new";
            await nodes[0].Service.UpdateJobAsync(null, request, Http.Ct);
            Assert.Equal("new", (await nodes[1].Service.LatestAsync(id, false))!.HandlerParam);
        }
        finally
        {
            await DisposeAsync(nodes, handlers);
        }
    }

    private static async Task<string?> FirstParamAsync(Node node)
    {
        var started = Stopwatch.GetTimestamp();
        while (node.Params.IsEmpty && Stopwatch.GetElapsedTime(started) < TimeSpan.FromSeconds(30))
        {
            await Task.Delay(50, Http.Ct);
        }
        return Assert.Single(node.Params);
    }

    /// <summary>任务表被锁住时，对账随令牌取消并放开任务管理的锁，解锁后恢复。</summary>
    [Fact]
    public async Task RefreshStopsReadingWhenCanceled()
    {
        Node[] nodes = [new(fixture, [])];
        try
        {
            await using (await NamedLockProbe.BlockTableAsync(fixture.Db, "infra_job"))
            {
                using var limit = CancellationTokenSource.CreateLinkedTokenSource(Http.Ct);
                limit.CancelAfter(TimeSpan.FromSeconds(1));
                var started = Stopwatch.GetTimestamp();
                await Assert.ThrowsAnyAsync<Exception>(() => nodes[0].Service.RefreshAsync(limit.Token));
                Assert.InRange(Stopwatch.GetElapsedTime(started), TimeSpan.Zero, TimeSpan.FromSeconds(10));
            }
            await nodes[0].Service.RefreshAsync(Http.Ct);
        }
        finally
        {
            await DisposeAsync(nodes, []);
        }
    }

    private static JobDefinition NewJob() => new(1, Guid.NewGuid().ToString("N"), null, "* * * * * ?", 0, 0);

    private static JobSaveReqVO Request(string handler) => new()
    {
        Name = "集群用例",
        HandlerName = handler,
        CronExpression = "0 0 0 1 1 ? 2099",
        RetryCount = 0,
        RetryInterval = 0,
    };

    private async Task<DateTimeOffset> RedisNowAsync()
    {
        var server = fixture.Redis.GetServers()[0];
        return new DateTimeOffset(await server.TimeAsync(), TimeSpan.Zero);
    }

    private static Task<long> DeleteKeysAsync(IDatabase db, JobDefinition job)
    {
        var prefix = "job:{" + job.HandlerName + "}:";
        return db.KeyDeleteAsync([prefix + "lock", prefix + "1:last"]);
    }

    private Task<int> CountAsync(string handler) =>
        fixture.Db.Create().QueryableNoTenant<JobDO>().Where(it => it.HandlerName == handler).CountAsync(Http.Ct);

    private async Task DisposeAsync(Node[] nodes, string[] handlers)
    {
        foreach (var node in nodes)
        {
            await node.DisposeAsync();
        }
        foreach (var handler in handlers)
        {
            await fixture.Db.Create().Ado.ExecuteCommandAsync("DELETE FROM infra_job WHERE handler_name = @handler", new { handler });
        }
    }

    /// <summary>一个集群实例：独立的调度器与任务服务，共用真库与 Redis；对账由用例直接调用。</summary>
    private sealed class Node : IAsyncDisposable
    {
        private readonly JobScheduler _scheduler;

        public Node(ServerFixture fixture, string[] handlers)
        {
            _scheduler = new JobScheduler(handlers.Select(name => new ParamHandler(name, Params)), new NoopLogs(), fixture.Clock.TimeZone,
                NullLogger<JobScheduler>.Instance);
            Service = new JobService(fixture.Db, fixture.Clock, _scheduler, fixture.Redis, NullLogger<JobService>.Instance);
            _scheduler.EnableCluster(new JobCluster(fixture.Redis), Service.LatestAsync, _ => Task.CompletedTask);
        }

        public JobService Service { get; }

        public JobScheduler Scheduler => _scheduler;

        /// <summary>本实例执行处理器时收到的参数。</summary>
        public ConcurrentQueue<string?> Params { get; } = new();

        public async ValueTask DisposeAsync()
        {
            using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(10));
            await _scheduler.StopAsync(limit.Token);
            _scheduler.Dispose();
            Service.Dispose();
        }
    }

    private sealed class ParamHandler(string name, ConcurrentQueue<string?> received) : IJobHandler
    {
        public string Name => name;

        public Task<string?> ExecuteAsync(string? param, CancellationToken cancellationToken)
        {
            received.Enqueue(param);
            return Task.FromResult<string?>(null);
        }
    }

    private sealed class NoopLogs : IJobLogSink
    {
        public Task<long> CreateJobLogAsync(long jobId, DateTimeOffset beginTime, string handlerName, string? handlerParam, int executeIndex,
            CancellationToken cancellationToken) => Task.FromResult(1L);

        public Task UpdateJobLogResultAsync(long logId, DateTimeOffset endTime, int duration, bool success, string? result,
            CancellationToken cancellationToken) => Task.CompletedTask;
    }
}

/// <summary>转发到真实 Redis，认领脚本（两个键）执行完后丢掉应答、报命令超时。DispatchProxy 要求可派生的公开类型。</summary>
public class LostReplyRedis : DispatchProxy
{
    private IDatabase _target = null!;

    public static IDatabase Wrap(IDatabase target)
    {
        var proxy = Create<IDatabase, LostReplyRedis>();
        ((LostReplyRedis)(object)proxy)._target = target;
        return proxy;
    }

    protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
    {
        ArgumentNullException.ThrowIfNull(targetMethod);
        var result = targetMethod.Invoke(_target, args);
        return targetMethod.Name == nameof(IDatabase.ScriptEvaluateAsync) && args is [string, RedisKey[] { Length: 2 }, ..]
            ? LoseReplyAsync((Task<RedisResult>)result!)
            : result;
    }

    private static async Task<RedisResult> LoseReplyAsync(Task<RedisResult> reply)
    {
#pragma warning disable VSTHRD003 // reply 是本代理刚发出的命令
        await reply.ConfigureAwait(false);
#pragma warning restore VSTHRD003
#pragma warning disable CS0618 // 合成的超时，旧构造函数缺的 CommandFlags 与被测逻辑无关
        throw new RedisTimeoutException("Timeout performing EVAL (5000ms)", CommandStatus.Sent);
#pragma warning restore CS0618
    }
}
