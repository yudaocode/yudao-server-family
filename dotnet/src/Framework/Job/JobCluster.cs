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
    private JobCluster? _cluster;
    private Func<JobDefinition, bool, Task<bool>>? _current;

    public bool Matches(JobDefinition definition) => EntryOf(definition.Id)?.Definition == definition;

    public void EnableCluster(JobCluster cluster, Func<JobDefinition, bool, Task<bool>> current, Func<CancellationToken, Task> refresh)
    {
        _cluster = cluster;
        _current = current;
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
                    await refresh(token).ConfigureAwait(false);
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

    // 调用方在调度锁内检查过任务和停止状态。执行与等待租约都在锁外。
    private void QueueCluster(JobDefinition definition, DateTimeOffset? planned)
    {
        _running.Increment();
        _ = Task.Run(async () =>
        {
            try
            {
                await using var lease = new JobLease(_cluster!.Database, definition, _handlerCts.Token);
                var manual = planned is null;
                while (!IsStopping())
                {
                    var result = await lease.ClaimAsync(planned).ConfigureAwait(false);
                    // 本机到达整秒时 Redis 可能还未到点。仅复核一次原时刻，仍由 Redis 判定。
                    if (!manual && result == "outside")
                    {
                        await Task.Delay(100, _stoppedCts.Token).ConfigureAwait(false);
                        result = await lease.ClaimAsync(planned).ConfigureAwait(false);
                    }
                    if (result == "ok")
                    {
                        if (await _current!(definition, manual).ConfigureAwait(false))
                        {
                            await ExecuteAsync(definition, manual ? 0 : definition.RetryCount, definition.RetryInterval, lease).ConfigureAwait(false);
                        }
                        return;
                    }
                    if (result == "outside")
                    {
                        LogOutsideWindow(_logger, definition.Id, planned);
                    }
                    if (!manual || result != "busy")
                    {
                        return;
                    }
                    await Task.Delay(200, _stoppedCts.Token).ConfigureAwait(false);
                }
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
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "任务 {JobId} 的计划 {Planned} 超出 Redis 认领时间窗口")]
    private static partial void LogOutsideWindow(ILogger logger, long jobId, DateTimeOffset? planned);

    [LoggerMessage(Level = LogLevel.Warning, Message = "集群调度同步失败 {Type}")]
    private static partial void LogRefreshFailed(ILogger logger, string type);
}

internal sealed class JobLease : IAsyncDisposable
{
    private const string Claim = """
-- 自动触发即使遇到忙锁，也要记下计划时刻，避免迟到的实例补跑。
if ARGV[1] ~= 'manual' then
    local now = tonumber(redis.call('TIME')[1])
    local fire = tonumber(ARGV[1])
    if fire > now or fire < now - tonumber(ARGV[4]) then return 'outside' end
    if tonumber(redis.call('GET', KEYS[1]) or '-1') >= fire then return 'duplicate' end
    redis.call('SET', KEYS[1], ARGV[1])
end
if redis.call('SET', KEYS[2], ARGV[2], 'NX', 'PX', ARGV[3]) then return 'ok' end
return 'busy'
""";
    private const string Owner = """
-- 不续租或删除其他实例后来取得的锁。
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if ARGV[2] == 'release' then return redis.call('DEL', KEYS[1]) end
return redis.call('PEXPIRE', KEYS[1], ARGV[2])
""";
    private const int Duration = 30000;
    private readonly IDatabase _redis;
    private readonly RedisKey _last;
    private readonly RedisKey _lock;
    private readonly string _token = Guid.NewGuid().ToString("N");
    private readonly CancellationTokenSource _lost;
    private Task? _renewal;

    public JobLease(IDatabase redis, JobDefinition job, CancellationToken shutdown)
    {
        _redis = redis;
        var prefix = "job:{" + job.HandlerName + "}:";
        _last = prefix + job.Id.ToString(CultureInfo.InvariantCulture) + ":last";
        _lock = prefix + "lock";
        _lost = CancellationTokenSource.CreateLinkedTokenSource(shutdown);
    }

    public CancellationToken Token => _lost.Token;

    public async Task<string?> ClaimAsync(DateTimeOffset? planned)
    {
        var at = planned?.ToUnixTimeSeconds().ToString(CultureInfo.InvariantCulture) ?? "manual";
        var result = (string?)await _redis.ScriptEvaluateAsync(Claim, [_last, _lock], [at, _token, Duration, 5]).ConfigureAwait(false);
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
                await _redis.ScriptEvaluateAsync(Owner, [_lock], [_token, "release"]).ConfigureAwait(false);
            }
        }
        finally
        {
            _lost.Dispose();
        }
    }
}
