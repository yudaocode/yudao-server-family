using System.Diagnostics;
using System.Globalization;
using Microsoft.Extensions.Logging;
using StackExchange.Redis;

namespace Yudao.Framework.Job;

/// <summary>集群调度只在显式开启时装配，计划认领和处理器互斥均使用 Redis。</summary>
public sealed class JobCluster(IConnectionMultiplexer redis)
{
    internal IDatabase Database => redis.GetDatabase();
}

public sealed partial class JobScheduler
{
    /// <summary>每轮对账的时限，数据库卡住时放开任务管理的锁，下轮重试。</summary>
    private static readonly TimeSpan RefreshTimeout = TimeSpan.FromSeconds(3);

    /// <summary>处理器仍在执行时再次尝试认领的间隔。积压的触发按它逐个补上，要明显短于最密的 Cron（每秒），否则追不平。</summary>
    private static readonly TimeSpan BusyPoll = TimeSpan.FromMilliseconds(200);

    private JobCluster? _cluster;
    private Func<long, bool, Task<JobDefinition?>>? _latest;

    public bool ClusterEnabled => _cluster is not null;

    /// <summary>该定义已在调度中，或已确认不再触发（重复调度结果相同）。</summary>
    public bool Matches(JobDefinition definition)
    {
        lock (_gate)
        {
            return _entries.TryGetValue(definition.Id, out var entry)
                ? entry.Definition == definition
                : _finished.GetValueOrDefault(definition.Id) == definition;
        }
    }

    /// <param name="cluster">认领用的 Redis。</param>
    /// <param name="latest">按任务编号（第二个参数为是否手动触发）重读当前定义，不应再执行时返回 null。</param>
    /// <param name="refresh">每秒一次的对账。</param>
    public void EnableCluster(JobCluster cluster, Func<long, bool, Task<JobDefinition?>> latest, Func<CancellationToken, Task> refresh)
    {
        _cluster = cluster;
        _latest = latest;
        _timers.Increment();
        _ = PollAsync(refresh, _stoppedCts.Token);
    }

    private async Task PollAsync(Func<CancellationToken, Task> refresh, CancellationToken token)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromSeconds(1));
        try
        {
            while (await timer.WaitForNextTickAsync(token).ConfigureAwait(false))
            {
                try
                {
                    using var limit = CancellationTokenSource.CreateLinkedTokenSource(token);
                    limit.CancelAfter(RefreshTimeout);
                    await refresh(limit.Token).ConfigureAwait(false);
                }
#pragma warning disable CA1031 // 数据库暂时不可用时保留现有计时器，下轮重试
                catch (Exception error) when (!token.IsCancellationRequested)
#pragma warning restore CA1031
                {
                    LogRefreshFailed(_logger, error.GetType().Name);
                }
            }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested)
        {
        }
        finally
        {
            _timers.Decrement();
        }
    }

    /// <summary>
    /// 到点的触发：处理器仍在执行（含其它实例与手动触发）时不持锁等待，结束后补上，同一计划时刻只有一个实例认领到。返回已处理的计划时刻，
    /// 由其它实例执行、超出时间窗口或 Redis 故障而放弃的也算；认领之前被停止时返回 null。
    /// </summary>
    private async Task<DateTimeOffset?> FireClusterAsync(JobDefinition definition, Entry? entry, DateTimeOffset planned, CancellationToken stop)
    {
        var fire = planned;
        try
        {
            var lease = new JobLease(_cluster!.Database, definition, _handlerCts.Token);
            var started = false;
            try
            {
                string? result;
                while (true)
                {
                    fire = LatestDue(entry?.Cron, planned, fire);
                    result = await lease.ClaimInWindowAsync(fire, _time.GetUtcNow() - fire, stop).ConfigureAwait(false);
                    if (result != "busy")
                    {
                        break;
                    }
                    await Task.Delay(BusyPoll, _time, stop).ConfigureAwait(false);
                }
                if (result is "early" or "late")
                {
                    LogOutsideWindow(_logger, definition.Id, fire);
                }
                // 认领到之后不再看本实例的 entry，是否执行由库里的当前定义决定
                started = result == "ok" && TryStart(null, fire);
                if (started)
                {
                    RunCluster(definition, async () =>
                    {
                        await using var owned = lease;
                        await ExecuteClaimedAsync(owned, definition, fire).ConfigureAwait(false);
                    });
                }
            }
            finally
            {
                if (!started)
                {
                    await lease.DisposeAsync().ConfigureAwait(false);
                }
            }
        }
        catch (OperationCanceledException) when (stop.IsCancellationRequested)
        {
            return null;
        }
#pragma warning disable CA1031 // Redis 故障时放弃这一次，计时继续
        catch (Exception error)
#pragma warning restore CA1031
        {
            LogExecuteBroken(_logger, definition.Id, error.GetType().Name);
        }
        if (entry is not null)
        {
            lock (_gate)
            {
                entry.Fired = fire;
            }
        }
        return fire;
    }

    // 手动触发。调用方在调度锁内检查过停止状态，等待租约与执行都在锁外。
    private void QueueCluster(JobDefinition definition)
    {
        _running.Increment();
        RunCluster(definition, async () =>
        {
            await using var lease = new JobLease(_cluster!.Database, definition, _handlerCts.Token);
            while (!IsStopping())
            {
                if (await lease.ClaimAsync(null).ConfigureAwait(false) == "ok")
                {
                    await ExecuteClaimedAsync(lease, definition, null).ConfigureAwait(false);
                    return;
                }
                await Task.Delay(BusyPoll, _stoppedCts.Token).ConfigureAwait(false);
            }
        });
    }

    /// <summary>在后台执行，结束时减去调用方已计入的正在执行数。</summary>
    private void RunCluster(JobDefinition definition, Func<Task> work) => _ = Task.Run(async () =>
    {
        try
        {
            await work().ConfigureAwait(false);
        }
        catch (OperationCanceledException) when (IsStopping())
        {
        }
#pragma warning disable CA1031 // Redis 或数据库故障时禁止无锁执行
        catch (Exception error)
#pragma warning restore CA1031
        {
            LogExecuteBroken(_logger, definition.Id, error.GetType().Name);
        }
        finally
        {
            _running.Decrement();
        }
    });

    /// <summary>认领后重读任务再执行；<paramref name="planned"/> 为 null 是手动触发，不重试。</summary>
    private async Task ExecuteClaimedAsync(JobLease lease, JobDefinition definition, DateTimeOffset? planned)
    {
        var manual = planned is null;
        var latest = await _latest!(definition.Id, manual).ConfigureAwait(false);
        if (Resolve(definition, latest, planned) is { } current)
        {
            await ExecuteAsync(current, manual ? 0 : current.RetryCount, current.RetryInterval, lease).ConfigureAwait(false);
        }
    }

    /// <summary>
    /// 认领后实际执行的定义，null 为不执行。本实例可能还没有同步到刚提交的修改，而计划时刻已经记下、其它实例不会再认领这一次：处理器未变且新表达式
    /// 同样在这一时刻触发时，按库里的最新定义执行。处理器已改时不执行，新处理器用另一组键，由已同步的实例触发。手动触发按点击时的定义执行，
    /// 任务仍存在即可（Java 的参数随触发器保存）。
    /// </summary>
    internal JobDefinition? Resolve(JobDefinition claimed, JobDefinition? latest, DateTimeOffset? planned)
    {
        if (latest is null)
        {
            return null;
        }
        if (planned is not { } fire)
        {
            return claimed;
        }
        if (latest.HandlerName != claimed.HandlerName)
        {
            return null;
        }
        return latest.CronExpression == claimed.CronExpression || TryParse(latest.CronExpression)?.GetNextValidTimeAfter(fire.AddSeconds(-1)) == fire
            ? latest
            : null;
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "任务 {JobId} 的计划 {Planned} 超出 Redis 认领时间窗口")]
    private static partial void LogOutsideWindow(ILogger logger, long jobId, DateTimeOffset? planned);

    [LoggerMessage(Level = LogLevel.Warning, Message = "集群调度同步失败 {Type}")]
    private static partial void LogRefreshFailed(ILogger logger, string type);
}

internal sealed class JobLease : IAsyncDisposable
{
    private const string EarlyPrefix = "early:";
    private const string Claim = """
-- 取得锁时才记下计划时刻：遇到忙锁的触发留待再次认领，其它实例随后对同一时刻得到 duplicate。
local auto = ARGV[1] ~= 'manual'
if auto then
    local time = redis.call('TIME')
    local now = tonumber(time[1])
    local fire = tonumber(ARGV[1])
    -- 尚早时返回还差的毫秒数，由调用方在窗口内等到点再认领。
    if fire > now then return 'early:' .. string.format('%d', (fire - now) * 1000 - math.floor(tonumber(time[2]) / 1000)) end
    if fire < now - tonumber(ARGV[4]) then return 'late' end
    if tonumber(redis.call('GET', KEYS[1]) or '-1') >= fire then return 'duplicate' end
end
if not redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return 'busy' end
if auto then redis.call('SET', KEYS[1], ARGV[1]) end
return 'ok'
""";
    private const string Owner = """
-- 不续租或删除其他实例后来取得的锁。
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if ARGV[2] == 'release' then return redis.call('DEL', KEYS[1]) end
return redis.call('PEXPIRE', KEYS[1], ARGV[2])
""";
    private const int Duration = 30000;

    /// <summary>计划时刻与 Redis 时钟允许的偏差（秒），早到和迟到相同。</summary>
    private const int WindowSeconds = 5;

    private readonly IDatabase _redis;
    private readonly RedisKey _last;
    private readonly RedisKey _lock;
    private readonly string _token = Guid.NewGuid().ToString("N");
    private readonly CancellationTokenSource _lost;
    private Task? _renewal;
    private bool _claimUnknown;

    public JobLease(IDatabase redis, JobDefinition job, CancellationToken shutdown)
    {
        _redis = redis;
        var prefix = "job:{" + job.HandlerName + "}:";
        _last = prefix + job.Id.ToString(CultureInfo.InvariantCulture) + ":last";
        _lock = prefix + "lock";
        _lost = CancellationTokenSource.CreateLinkedTokenSource(shutdown);
    }

    public CancellationToken Token => _lost.Token;

    /// <summary>
    /// 认领。本机时钟可能快于 Redis，尚早时不持锁等到 Redis 到点再认领，累计等待不超过 <see cref="WindowSeconds"/>，超出时返回 early。
    /// <paramref name="overdue"/> 是按本机时钟已逾期的时长（等处理器空闲、恢复后补上），不算作时钟偏差。
    /// </summary>
    public async Task<string?> ClaimInWindowAsync(DateTimeOffset planned, TimeSpan overdue, CancellationToken stop)
    {
        var started = Stopwatch.GetTimestamp();
        while (true)
        {
            var result = await ClaimAsync(planned, overdue).ConfigureAwait(false);
            if (result?.StartsWith(EarlyPrefix, StringComparison.Ordinal) != true)
            {
                return result;
            }
            var wait = TimeSpan.FromMilliseconds(long.Parse(result.AsSpan(EarlyPrefix.Length), CultureInfo.InvariantCulture));
            if (Stopwatch.GetElapsedTime(started) + wait > TimeSpan.FromSeconds(WindowSeconds))
            {
                return "early";
            }
            await Task.Delay(wait, stop).ConfigureAwait(false);
        }
    }

    public async Task<string?> ClaimAsync(DateTimeOffset? planned, TimeSpan overdue = default)
    {
        var window = WindowSeconds + (long)Math.Max(0, overdue.TotalSeconds);
        var at = planned?.ToUnixTimeSeconds().ToString(CultureInfo.InvariantCulture) ?? "manual";
        // 请求超时或断开时脚本可能已经加锁，释放时按令牌核对
        _claimUnknown = true;
        var result = (string?)await _redis.ScriptEvaluateAsync(Claim, [_last, _lock], [at, _token, Duration, window]).ConfigureAwait(false);
        _claimUnknown = false;
        if (result == "ok")
        {
            _renewal = MaintainAsync();
        }
        return result;
    }

    private async Task MaintainAsync()
    {
        using var timer = new PeriodicTimer(TimeSpan.FromMilliseconds(Duration / 3));
        try
        {
            while (await timer.WaitForNextTickAsync(Token).ConfigureAwait(false))
            {
                if (!await RenewAsync().ConfigureAwait(false))
                {
                    break;
                }
            }
        }
        catch (OperationCanceledException) when (Token.IsCancellationRequested)
        {
        }
    }

    public async Task<bool> RenewAsync()
    {
        try
        {
            if ((long)await _redis.ScriptEvaluateAsync(Owner, [_lock], [_token, Duration]).ConfigureAwait(false) == 1)
            {
                return !Token.IsCancellationRequested;
            }
        }
        catch (Exception error) when (error is RedisException or TimeoutException)
        {
            // Redis 超时和令牌不匹配都按失锁处理。
        }
        await _lost.CancelAsync().ConfigureAwait(false);
        return false;
    }

    public async ValueTask DisposeAsync()
    {
        try
        {
            if (_renewal is not null)
            {
                await _lost.CancelAsync().ConfigureAwait(false);
                await _renewal.WaitAsync(CancellationToken.None).ConfigureAwait(false);
            }
            if (_renewal is not null || _claimUnknown)
            {
                await _redis.ScriptEvaluateAsync(Owner, [_lock], [_token, "release"]).ConfigureAwait(false);
            }
        }
        finally
        {
            _lost.Dispose();
        }
    }
}
