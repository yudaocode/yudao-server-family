using Microsoft.Extensions.Logging;

namespace Yudao.Framework.Job;

/// <summary>
/// 任务调度器（dotnet/AGENTS.md 第 9 节，语义同 Go <c>framework/job.Scheduler</c>）：默认单实例，集群模式使用 Redis 认领，不读写 qrtz_*，
/// 不需要额外的表，调度状态保存在内存。
/// <list type="bullet">
/// <item>每个调度中的任务一个计时循环，按 Cron 与服务时区算出下一次触发，到点在线程池里执行处理器。
/// 停机期间错过的触发不补跑，启动后从下一次有效触发开始。</item>
/// <item>到点后先在锁内确认计时所属的 entry 仍是该任务当前的调度（未被替换、暂停或删除、未在停止），否则不执行；
/// 没有下一次触发（自然耗尽）或计算出错时，计时结束并移出调度，已被替换的新 entry 不受影响。</item>
/// <item>同一处理器同一时刻只执行一次（Java <c>@DisallowConcurrentExecution</c>，JobKey 即处理器名）：到点时该处理器仍在执行（含重试）
/// 则等它结束，再按计划时刻逐次补上；等了 60 秒以上时合并成一次（<see cref="LatestDue"/>）。等待期间被暂停、删除或替换的不再执行，暂停期间
/// 错过的触发在恢复后补上。手动触发排队等待，与其它执行串行。删除任务（<see cref="Remove"/>）时取消它排队中、尚未开始的手动触发。</item>
/// <item>失败后按重试次数与间隔（毫秒）重试，每次尝试写一条执行日志，execute_index 从 1 递增；手动触发不重试。</item>
/// <item>停止时不再触发、不再开始新的尝试（含已到点、尚未写日志的第一次），等计时循环与正在执行的处理器结束；到期后取消处理器的令牌，
/// 再至多等 <see cref="StopGrace"/> 让响应取消的处理器写完结果。执行日志的读写不用处理器的令牌，每次限时 10 秒，
/// <see cref="StopAsync"/> 返回时一并取消，之后不再等待写库（停机总期限）。</item>
/// </list>
/// </summary>
public sealed partial class JobScheduler : IDisposable
{
    /// <summary>每次写执行日志（创建与记结果）的时限。</summary>
    internal static readonly TimeSpan LogWriteTimeout = TimeSpan.FromSeconds(10);

    /// <summary>计时一次最长等待的片段：<see cref="Task.Delay(TimeSpan, TimeProvider, CancellationToken)"/> 的上限约 24 天。</summary>
    private static readonly TimeSpan MaxDelayChunk = TimeSpan.FromHours(6);

    /// <summary>Quartz 的 <c>org.quartz.jobStore.misfireThreshold</c>（Java 配置为 60000 毫秒）。</summary>
    private static readonly TimeSpan MisfireThreshold = TimeSpan.FromSeconds(60);

    private readonly Dictionary<string, IJobHandler> _handlers;
    private readonly IJobLogSink _logs;
    private readonly TimeProvider _time;
    private readonly ILogger _logger;

    private readonly CancellationTokenSource _handlerCts = new();
    private readonly CancellationTokenSource _logCts = new();
    private readonly CancellationTokenSource _stoppedCts = new();
    private int _disposed;

    private readonly Lock _gate = new();
    private readonly Dictionary<long, Entry> _entries = new();

    /// <summary>不再触发的定义（表达式不正确、已耗尽或计算出错），集群对账据此跳过，替换或停止调度时清除。</summary>
    private readonly Dictionary<long, JobDefinition> _finished = new();

    /// <summary>暂停的任务在暂停时的调度，恢复时据此补上错过的触发；重新调度、删除时清除，「同步」时重建。</summary>
    private readonly Dictionary<long, Entry> _paused = new();
    private readonly Dictionary<string, SemaphoreSlim> _busy = new(StringComparer.Ordinal);
    private readonly Dictionary<long, HashSet<PendingTrigger>> _pending = new();
    private readonly WorkCounter _running = new();
    private readonly WorkCounter _timers = new();
    private bool _stopping;

    /// <param name="handlers">按 <see cref="IJobHandler.Name"/> 登记，重名时后者覆盖。</param>
    /// <param name="logs">执行日志的写入。</param>
    /// <param name="timeZone">Cron 换算的时区（服务时区）。</param>
    /// <param name="logger">日志。</param>
    /// <param name="timeProvider">时钟，默认系统时钟。</param>
    public JobScheduler(IEnumerable<IJobHandler> handlers, IJobLogSink logs, TimeZoneInfo timeZone, ILogger<JobScheduler> logger,
        TimeProvider? timeProvider = null)
    {
        ArgumentNullException.ThrowIfNull(handlers);
        _logs = logs ?? throw new ArgumentNullException(nameof(logs));
        TimeZone = timeZone ?? throw new ArgumentNullException(nameof(timeZone));
        _logger = logger ?? throw new ArgumentNullException(nameof(logger));
        _time = timeProvider ?? TimeProvider.System;
        _handlers = new Dictionary<string, IJobHandler>(StringComparer.Ordinal);
        foreach (var handler in handlers)
        {
            _handlers[handler.Name] = handler;
        }
    }

    /// <summary>Cron 换算的时区。</summary>
    public TimeZoneInfo TimeZone { get; }

    /// <summary>停止到期取消处理器之后，再等处理器结束、写完执行日志的时限。</summary>
    internal TimeSpan StopGrace { get; init; } = TimeSpan.FromSeconds(3);

    /// <summary>处理器的令牌：<see cref="StopAsync"/> 到期时取消（测试观察用）。</summary>
    internal CancellationToken HandlerToken => _handlerCts.Token;

    /// <summary>追加登记处理器（重名时后者覆盖）。只在装配阶段、开始调度与对外服务之前调用：之后登记表只读，不加锁。</summary>
    public void Register(params IJobHandler[] handlers)
    {
        foreach (var handler in handlers)
        {
            _handlers[handler.Name] = handler;
        }
    }

    /// <summary>处理器是否已登记（Java 按 Bean 名查找 JobHandler）。</summary>
    public bool HasHandler(string name) => _handlers.ContainsKey(name);

    /// <summary>
    /// 按 <paramref name="definition"/> 替换该任务的调度，返回是否在调度中：表达式不能解析、没有下一次触发或计算出错时
    /// 只停止旧的调度、不登记（不计为调度成功）。正在执行的处理器与排队中的手动触发不受影响。
    /// 任务由 <see cref="Unschedule"/> 暂停、处理器与表达式都没有变时，接着暂停前的下一次触发，已过的随即补上（Quartz resumeTrigger）。
    /// </summary>
    public bool Schedule(JobDefinition definition)
    {
        ArgumentNullException.ThrowIfNull(definition);
        var cron = TryParse(definition.CronExpression);
        DateTimeOffset? first = null;
        var failed = false;
        DateTimeOffset? resumed = null;
        var from = _time.GetUtcNow();
        lock (_gate)
        {
            if (_paused.TryGetValue(definition.Id, out var paused) && paused.Definition.HandlerName == definition.HandlerName
                && paused.Definition.CronExpression == definition.CronExpression)
            {
                if (paused.Fired is { } fired)
                {
                    from = fired;
                }
                else
                {
                    resumed = paused.First;
                }
            }
        }
        if (cron is not null)
        {
            try
            {
                first = resumed ?? cron.GetNextValidTimeAfter(from);
                if (first is { } due)
                {
                    first = LatestDue(cron, due, due);
                }
            }
            catch (CronComputeException exception)
            {
                failed = true;
                LogFirstFireFailed(_logger, definition.Id, exception.JavaException);
            }
        }
        return ScheduleCore(definition, cron, first, failed);
    }

    /// <summary>
    /// 同 <see cref="Schedule"/>，但第一次触发用调用方先算好的 <paramref name="first"/>（任务创建、修改在写库之后、提交之前按同一表达式算出，
    /// 对应 Quartz 加入调度时存进触发器的下一次触发时间）：first 已过时立即触发，之后从 first 起算（逾期 60 秒以上时见
    /// <see cref="LatestDue"/>）；没有之后的触发时计时随之结束。
    /// 不会因为提交期间这一时刻已过而跳过一次性任务的最后一次触发。
    /// </summary>
    public bool ScheduleFirst(JobDefinition definition, DateTimeOffset first)
    {
        ArgumentNullException.ThrowIfNull(definition);
        return ScheduleCore(definition, TryParse(definition.CronExpression), first, false);
    }

    private CronExpression? TryParse(string expression)
    {
        try
        {
            return new CronExpression(expression, TimeZone);
        }
        catch (CronParseException)
        {
            return null;
        }
    }

    private bool ScheduleCore(JobDefinition definition, CronExpression? cron, DateTimeOffset? first, bool failed)
    {
        List<CancellationTokenSource> cancel = [];
        bool scheduled;
        lock (_gate)
        {
            UnscheduleLocked(definition.Id, cancel);
            _paused.Remove(definition.Id);
            if (_stopping)
            {
                scheduled = false;
            }
            else if (cron is null)
            {
                scheduled = false;
                LogBadCron(_logger, definition.Id);
            }
            else if (failed)
            {
                scheduled = false;
            }
            else if (first is null)
            {
                scheduled = false;
                LogNoFirstFire(_logger, definition.Id);
            }
            else
            {
                var entry = new Entry(definition, cron, first.Value);
                _entries[definition.Id] = entry;
                _timers.Increment();
                _ = Task.Run(() => LoopAsync(entry));
                scheduled = true;
            }
            if (!scheduled)
            {
                _finished[definition.Id] = definition;
            }
        }
        Cancel(cancel);
        return scheduled;
    }

    /// <summary>停止该任务的调度（暂停），等待处理器空闲的触发不再执行；正在执行的处理器与排队中的手动触发不受影响。</summary>
    public void Unschedule(long id)
    {
        List<CancellationTokenSource> cancel = [];
        lock (_gate)
        {
            if (_entries.TryGetValue(id, out var entry))
            {
                _paused[id] = entry;
            }
            UnscheduleLocked(id, cancel);
        }
        Cancel(cancel);
    }

    /// <summary>
    /// 任务已删除：停止调度，并取消它排队中、尚未开始的手动触发（Java deleteJob 连同任务的触发器一起删除）。
    /// 正在执行的处理器不受影响。
    /// </summary>
    public void Remove(long id)
    {
        List<CancellationTokenSource> cancel = [];
        lock (_gate)
        {
            UnscheduleLocked(id, cancel);
            _paused.Remove(id);
            if (_pending.Remove(id, out var queued))
            {
                foreach (var trigger in queued)
                {
                    trigger.Cancelled = true;
                }
            }
        }
        Cancel(cancel);
    }

    /// <summary>
    /// 「同步」重建触发器（Java syncJob 先删再加，暂停的随后暂停）：停止旧的调度，记下从当前整秒起（含本秒）的第一次触发，此前错过的不再补。
    /// 随后的 <see cref="Schedule"/> 从它开始：开启的任务立即调用，暂停的任务到恢复时调用。
    /// </summary>
    public void Rebuild(JobDefinition definition)
    {
        ArgumentNullException.ThrowIfNull(definition);
        var cron = TryParse(definition.CronExpression);
        DateTimeOffset? first = null;
        try
        {
            first = cron?.GetNextValidTimeAfter(_time.GetUtcNow().AddSeconds(-1));
        }
        catch (CronComputeException)
        {
            // Schedule 重新计算时同样出错并记日志
        }
        List<CancellationTokenSource> cancel = [];
        lock (_gate)
        {
            UnscheduleLocked(definition.Id, cancel);
            _paused.Remove(definition.Id);
            if (first is { } at)
            {
                _paused[definition.Id] = new Entry(definition, cron!, at);
            }
        }
        Cancel(cancel);
    }

    private void UnscheduleLocked(long id, List<CancellationTokenSource> cancel)
    {
        _finished.Remove(id);
        if (_entries.Remove(id, out var entry))
        {
            cancel.Add(entry.StopSource);
        }
    }

    /// <summary>取消放在锁外：已取消的计时循环可能在取消的线程上同步继续执行。</summary>
    private static void Cancel(List<CancellationTokenSource> sources)
    {
        foreach (var source in sources)
        {
            source.Cancel();
        }
    }

    /// <summary>调度中的任务编号，升序。</summary>
    public IReadOnlyList<long> ScheduledIds()
    {
        lock (_gate)
        {
            return [.. _entries.Keys.Order()];
        }
    }

    /// <summary>调度中或有排队中手动触发的任务编号，升序（「同步」据此找出库里已没有的任务）。</summary>
    public IReadOnlyList<long> KnownIds()
    {
        lock (_gate)
        {
            return [.. _entries.Keys.Union(_pending.Keys).Order()];
        }
    }

    internal Entry? EntryOf(long id)
    {
        lock (_gate)
        {
            return _entries.GetValueOrDefault(id);
        }
    }

    internal int PendingCount(long id)
    {
        lock (_gate)
        {
            return _pending.TryGetValue(id, out var queued) ? queued.Count : 0;
        }
    }

    private async Task LoopAsync(Entry entry)
    {
        try
        {
            DateTimeOffset? next = entry.First; // 第一次用 Schedule 算好的触发时间
            while (next is { } planned)
            {
                if (!await WaitUntilAsync(planned, entry.StopSource.Token).ConfigureAwait(false)
                    || await FireAsync(entry.Definition, entry, planned).ConfigureAwait(false) is not { } fired)
                {
                    return;
                }
                next = Following(entry, fired);
            }
        }
        finally
        {
            _timers.Decrement();
        }
    }

    /// <summary>从计划时刻 <paramref name="fired"/>（不是当前时刻）起算下一次触发；没有或计算出错时移出调度，返回 null。</summary>
    private DateTimeOffset? Following(Entry entry, DateTimeOffset fired)
    {
        try
        {
            if (entry.Cron.GetNextValidTimeAfter(fired) is { } next)
            {
                return next;
            }
            LogNoNextFire(_logger, entry.Definition.Id);
        }
        catch (CronComputeException exception)
        {
            LogNextFireFailed(_logger, entry.Definition.Id, exception.JavaException);
        }
        Retire(entry);
        return null;
    }

    /// <summary>
    /// 现在应执行的计划时刻：逾期不到 60 秒时就是 <paramref name="planned"/>，错过的逐次补上；60 秒以上按 Quartz 的 misfire 只补一次
    /// （FIRE_ONCE_NOW，之后从当前时刻起算），取不晚于现在的最后一个计划时刻，各实例得到的值相同。<paramref name="from"/> 是查找的起点。
    /// </summary>
    private DateTimeOffset LatestDue(CronExpression? cron, DateTimeOffset planned, DateTimeOffset from)
    {
        var now = _time.GetUtcNow();
        if (cron is null || now - planned < MisfireThreshold)
        {
            return planned;
        }
        var fire = from;
        try
        {
            while (cron.GetNextValidTimeAfter(fire) is { } later && later <= now)
            {
                fire = later;
            }
        }
        catch (CronComputeException)
        {
            // 随后算下一次时同样出错，由 Following 停止调度
        }
        return fire;
    }

    /// <summary>等到 <paramref name="next"/>，返回 true；等待期间被停止（暂停、替换、删除、停止服务）返回 false。</summary>
    private async Task<bool> WaitUntilAsync(DateTimeOffset next, CancellationToken stop)
    {
        while (true)
        {
            var remaining = next - _time.GetUtcNow();
            if (remaining <= TimeSpan.Zero)
            {
                return !stop.IsCancellationRequested;
            }
            try
            {
                await Task.Delay(remaining < MaxDelayChunk ? remaining : MaxDelayChunk, _time, stop).ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                return false;
            }
        }
    }

    /// <summary>计时结束（没有下一次触发或计算出错）：<paramref name="entry"/> 仍是该任务当前的 entry 时移出调度；已被替换的新 entry 不动。</summary>
    internal void Retire(Entry entry)
    {
        List<CancellationTokenSource> cancel = [];
        lock (_gate)
        {
            if (_entries.TryGetValue(entry.Definition.Id, out var current) && ReferenceEquals(current, entry))
            {
                UnscheduleLocked(entry.Definition.Id, cancel);
                _finished[entry.Definition.Id] = entry.Definition;
            }
        }
        Cancel(cancel);
    }

    /// <summary>
    /// Cron 到点：等处理器空闲后在线程池里开始执行，返回实际执行的计划时刻，不等执行结束。<paramref name="entry"/> 不为 null 时，等待期间或
    /// 开始之前它不再是该任务当前的 entry（暂停、删除、替换）则不执行并返回 null，计时随之结束。
    /// </summary>
    internal async Task<DateTimeOffset?> FireAsync(JobDefinition definition, Entry? entry, DateTimeOffset planned)
    {
        var stop = entry?.StopSource.Token ?? _stoppedCts.Token;
        if (_cluster is not null)
        {
            return await FireClusterAsync(definition, entry, planned, stop).ConfigureAwait(false);
        }
        SemaphoreSlim semaphore;
        lock (_gate)
        {
            semaphore = SemaphoreLocked(definition.HandlerName);
        }
        try
        {
            await semaphore.WaitAsync(stop).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            return null;
        }
        var fire = LatestDue(entry?.Cron, planned, planned);
        if (!TryStart(entry, fire))
        {
            semaphore.Release();
            return null;
        }
        _ = Task.Run(async () =>
        {
            try
            {
                await ExecuteAsync(definition, definition.RetryCount, definition.RetryInterval).ConfigureAwait(false);
            }
            finally
            {
                semaphore.Release();
                _running.Decrement();
            }
        });
        return fire;
    }

    /// <summary>在锁内确认未在停止、<paramref name="entry"/> 仍是当前的调度，记下计划时刻并计入正在执行。</summary>
    private bool TryStart(Entry? entry, DateTimeOffset fire)
    {
        lock (_gate)
        {
            if (_stopping)
            {
                return false;
            }
            if (entry is not null)
            {
                if (!_entries.TryGetValue(entry.Definition.Id, out var current) || !ReferenceEquals(current, entry))
                {
                    return false;
                }
                entry.Fired = fire;
            }
            _running.Increment();
            return true;
        }
    }

    /// <summary>
    /// 「执行一次」：后台执行一次、不重试（<c>SchedulerManager#triggerJob</c> 不带重试参数），与同一处理器的其它执行串行；
    /// 立即返回，不等待结果。停止中时什么也不做；排队期间任务被 <see cref="Remove"/> 或调度器停止时不再执行。
    /// </summary>
    public void Trigger(JobDefinition definition)
    {
        ArgumentNullException.ThrowIfNull(definition);
        SemaphoreSlim semaphore;
        var pending = new PendingTrigger();
        lock (_gate)
        {
            if (_stopping)
            {
                return;
            }
            if (_cluster is not null)
            {
                QueueCluster(definition);
                return;
            }
            semaphore = SemaphoreLocked(definition.HandlerName);
            if (!_pending.TryGetValue(definition.Id, out var queued))
            {
                queued = [];
                _pending[definition.Id] = queued;
            }
            queued.Add(pending);
            _running.Increment();
        }
        _ = Task.Run(async () =>
        {
            try
            {
                try
                {
                    await semaphore.WaitAsync(_stoppedCts.Token).ConfigureAwait(false);
                }
                catch (OperationCanceledException)
                {
                    Dequeue(definition.Id, pending);
                    return;
                }
                try
                {
                    if (Dequeue(definition.Id, pending))
                    {
                        await ExecuteAsync(definition, 0, 0).ConfigureAwait(false);
                    }
                }
                finally
                {
                    semaphore.Release();
                }
            }
            finally
            {
                _running.Decrement();
            }
        });
    }

    /// <summary>排队结束（已取得处理器或调度器停止）：移出排队记录，返回是否仍可开始（未被 Remove 取消、未在停止）。</summary>
    private bool Dequeue(long id, PendingTrigger pending)
    {
        lock (_gate)
        {
            if (_pending.TryGetValue(id, out var queued))
            {
                queued.Remove(pending);
                if (queued.Count == 0)
                {
                    _pending.Remove(id);
                }
            }
            return !pending.Cancelled && !_stopping;
        }
    }

    private SemaphoreSlim SemaphoreLocked(string handlerName)
    {
        if (!_busy.TryGetValue(handlerName, out var semaphore))
        {
            semaphore = new SemaphoreSlim(1, 1);
            _busy[handlerName] = semaphore;
        }
        return semaphore;
    }

    private bool IsStopping()
    {
        lock (_gate)
        {
            return _stopping;
        }
    }

    /// <summary>
    /// <c>JobHandlerInvoker#executeInternal</c> 与 <c>handleException</c>：每次尝试先写 RUNNING 日志再执行处理器，
    /// 写日志失败时不执行处理器、按失败处理（Java 的 createJobLog 在同一个 try 里）。
    /// 停止开始后不再开始新的尝试（含第一次：到点或出队之后、写日志之前停止的同样不执行）。
    /// </summary>
    internal async Task ExecuteAsync(JobDefinition definition, int retryCount, int retryInterval, JobLease? lease = null)
    {
        using var stop = lease is null ? null : CancellationTokenSource.CreateLinkedTokenSource(_stoppedCts.Token, lease.Token);
        var stopping = stop?.Token ?? _stoppedCts.Token;
        try
        {
            for (var refireCount = 0; ; refireCount++)
            {
                if (IsStopping() || stopping.IsCancellationRequested)
                {
                    return;
                }
                var success = await AttemptAsync(definition, refireCount + 1, lease).ConfigureAwait(false);
                if (success || refireCount >= retryCount)
                {
                    return;
                }
                if (retryInterval > 0)
                {
                    try
                    {
                        await Task.Delay(TimeSpan.FromMilliseconds(retryInterval), _time, stopping).ConfigureAwait(false);
                    }
                    catch (OperationCanceledException)
                    {
                        return;
                    }
                }
            }
        }
#pragma warning disable CA1031 // 执行任务在后台线程，尝试内部已记录失败；这里兜底，不让异常成为未观察的任务异常
        catch (Exception exception)
#pragma warning restore CA1031
        {
            LogExecuteBroken(_logger, definition.Id, exception.GetType().Name);
        }
    }

    private async Task<bool> AttemptAsync(JobDefinition definition, int executeIndex, JobLease? lease)
    {
        var begin = _time.GetUtcNow();
        long logId = 0;
        string? result = null;
        Exception? error = null;
        try
        {
            using var createSource = CancellationTokenSource.CreateLinkedTokenSource(_logCts.Token);
            createSource.CancelAfter(LogWriteTimeout);
            createSource.Token.ThrowIfCancellationRequested();
            logId = await _logs.CreateJobLogAsync(definition.Id, begin, definition.HandlerName, definition.HandlerParam, executeIndex,
                createSource.Token).WaitAsync(createSource.Token).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 创建日志失败（含限时与停机取消）按失败处理，不执行处理器
        catch (Exception exception)
#pragma warning restore CA1031
        {
            error = exception;
            logId = 0;
            LogCreateFailed(_logger, definition.Id, exception.GetType().Name);
        }
        if (error is null)
        {
            // 写日志期间停止已到期（处理器的令牌已取消）：不再开始处理器，按失败记结果
            if (_handlerCts.IsCancellationRequested || (lease is not null && !await lease.RenewAsync().ConfigureAwait(false)))
            {
                error = new OperationCanceledException(lease?.Token ?? _handlerCts.Token);
            }
            else
            {
                (result, error) = await InvokeAsync(definition, lease?.Token ?? _handlerCts.Token).ConfigureAwait(false);
            }
        }
        var end = _time.GetUtcNow();
        var success = error is null;
        if (error is not null)
        {
            result = RootCauseMessage(error);
            LogFailed(_logger, definition.Id, definition.HandlerName, executeIndex, error.GetType().Name, result);
        }
        if (logId != 0)
        {
            var duration = (int)(end - begin).TotalMilliseconds;
            // 不用处理器的令牌：停止到期取消处理器后，结果照常写入（限时、不晚于 StopAsync 返回），不留在 RUNNING
            try
            {
                using var updateSource = CancellationTokenSource.CreateLinkedTokenSource(_logCts.Token);
                updateSource.CancelAfter(LogWriteTimeout);
                updateSource.Token.ThrowIfCancellationRequested();
                await _logs.UpdateJobLogResultAsync(logId, end, duration, success, result, updateSource.Token)
                    .WaitAsync(updateSource.Token).ConfigureAwait(false);
            }
#pragma warning disable CA1031 // 记结果失败只记日志（Java 同样只记错误），日志停在 RUNNING
            catch (Exception exception)
#pragma warning restore CA1031
            {
                LogUpdateFailed(_logger, definition.Id, logId, success, exception.GetType().Name);
            }
        }
        return success;
    }

    /// <summary>执行处理器；未登记时同 Java <c>applicationContext.getBean</c> 的异常，处理器抛出的异常记为失败。</summary>
    private async Task<(string? Result, Exception? Error)> InvokeAsync(JobDefinition definition, CancellationToken token)
    {
        if (!_handlers.TryGetValue(definition.HandlerName, out var handler))
        {
            return (null, new JobHandlerNotFoundException(definition.HandlerName));
        }
        try
        {
            return (await handler.ExecuteAsync(definition.HandlerParam, token).ConfigureAwait(false), null);
        }
#pragma warning disable CA1031 // 处理器的任何异常都记为失败，不影响调度
        catch (Exception exception)
#pragma warning restore CA1031
        {
            return (null, exception);
        }
    }

    /// <summary>
    /// 执行日志的结果：沿 InnerException 取最内层异常的消息（Java <c>getRootCauseMessage</c> 取根因异常的「类简称: 消息」，
    /// .NET 的异常类型名与 Java 不对应，只取消息；未登记的处理器的消息本身就按 Java 的写法）。
    /// </summary>
    internal static string RootCauseMessage(Exception error)
    {
        while (error.InnerException is { } inner)
        {
            error = inner;
        }
        return error.Message;
    }

    /// <summary>
    /// 停止接受触发（<see cref="StopAsync"/> 的第一步，不等待）：此后不再触发、不再开始新的尝试，重试等待与排队的手动触发立即结束，
    /// 调度全部移除、<see cref="Schedule"/> 不再登记；正在执行的处理器继续，由随后的 <see cref="StopAsync"/> 等待。
    /// 应用停机时先于 HTTP 排空调用，对应 Spring 先停 SchedulerFactoryBean（SmartLifecycle，Quartz standby）、再优雅关闭 Web 服务器的顺序。
    /// 可重复调用。
    /// </summary>
    public void Standby()
    {
        if (Volatile.Read(ref _disposed) != 0)
        {
            return;
        }
        StandbyCore();
    }

    private void StandbyCore()
    {
        List<CancellationTokenSource> cancel = [];
        var first = false;
        lock (_gate)
        {
            if (!_stopping)
            {
                _stopping = true;
                first = true;
            }
            foreach (var id in _entries.Keys.ToList())
            {
                UnscheduleLocked(id, cancel);
            }
        }
        if (first)
        {
            _stoppedCts.Cancel();
        }
        Cancel(cancel);
    }

    /// <summary>
    /// 停止调度：不再触发、不再开始新的尝试（重试等待与排队的手动触发立即结束），等计时循环与正在执行的处理器结束并返回 true。
    /// <paramref name="cancellationToken"/> 结束时取消处理器的令牌（协作取消），再至多等 <see cref="StopGrace"/> 让响应取消的处理器写完
    /// 执行日志，返回 false；仍不结束的处理器不再等待。等待计时、等待处理器与写执行日志共用这一个总期限：总时长不超过令牌的时限
    /// 加 <see cref="StopGrace"/>，返回前取消执行日志的令牌，之后仍在运行的处理器不再等待写库（进程随后退出）。
    /// </summary>
    public async Task<bool> StopAsync(CancellationToken cancellationToken)
    {
        if (Volatile.Read(ref _disposed) != 0)
        {
            return true;
        }
        Standby();
        try
        {
            var done = Task.WhenAll(_timers.WhenIdle, _running.WhenIdle);
            var expired = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            using var registration = cancellationToken.Register(() => expired.TrySetResult());
            if (await Task.WhenAny(done, expired.Task).ConfigureAwait(false) == done)
            {
                await _handlerCts.CancelAsync().ConfigureAwait(false);
                return true;
            }
            await _handlerCts.CancelAsync().ConfigureAwait(false);
            if (await Task.WhenAny(done, Task.Delay(StopGrace, _time, CancellationToken.None)).ConfigureAwait(false) != done)
            {
                LogStopGraceExpired(_logger);
            }
            return false;
        }
        finally
        {
            await _logCts.CancelAsync().ConfigureAwait(false);
        }
    }

    /// <summary>
    /// 释放：先停止接受触发并取消处理器与执行日志的令牌，再释放。之后的 <see cref="Standby"/>、<see cref="StopAsync"/> 直接返回
    /// （集成测试夹具释放 WebApplicationFactory 时，主机在调度器已释放后又调用了 StopAsync，曾抛 ObjectDisposedException）。
    /// </summary>
    public void Dispose()
    {
        if (Interlocked.Exchange(ref _disposed, 1) != 0)
        {
            return;
        }
        StandbyCore();
        _handlerCts.Cancel();
        _logCts.Cancel();
        _handlerCts.Dispose();
        _logCts.Dispose();
        _stoppedCts.Dispose();
    }

    /// <summary>一个调度中的任务：定义、解析好的表达式、第一次触发与计时的停止信号。</summary>
    internal sealed class Entry(JobDefinition definition, CronExpression cron, DateTimeOffset first)
    {
        public JobDefinition Definition { get; } = definition;

        public CronExpression Cron { get; } = cron;

        /// <summary>第一次触发：Schedule 时算出，或 ScheduleFirst 传入（可能已过，立即触发）。</summary>
        public DateTimeOffset First { get; } = first;

        /// <summary>已处理的最后一个计划时刻，在调度器的锁内读写；恢复调度时从它起算。</summary>
        public DateTimeOffset? Fired { get; set; }

        public CancellationTokenSource StopSource { get; } = new();
    }

    /// <summary>一次排队中的手动触发；<see cref="Cancelled"/> 由 <see cref="Remove"/> 在锁内置位。</summary>
    private sealed class PendingTrigger
    {
        public bool Cancelled { get; set; }
    }

    /// <summary>计数器：归零时 <see cref="WhenIdle"/> 完成。只在调度器的锁保护下增加（停止后不再增加），所以不会在等待期间从零重新开始。</summary>
    private sealed class WorkCounter
    {
        private readonly Lock _lock = new();
        private int _count;
        private TaskCompletionSource _idle = NewCompleted();

        public Task WhenIdle
        {
            get
            {
                lock (_lock)
                {
#pragma warning disable VSTHRD003 // 计数器自己的完成信号，不是需要 JoinableTaskFactory 的外部任务
                    return _idle.Task;
#pragma warning restore VSTHRD003
                }
            }
        }

        public void Increment()
        {
            lock (_lock)
            {
                if (_count++ == 0)
                {
                    _idle = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
                }
            }
        }

        public void Decrement()
        {
            lock (_lock)
            {
                if (--_count == 0)
                {
                    _idle.TrySetResult();
                }
            }
        }

        private static TaskCompletionSource NewCompleted()
        {
            var source = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            source.SetResult();
            return source;
        }
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "定时任务的 CRON 表达式不正确，不调度 jobId={JobId}")]
    private static partial void LogBadCron(ILogger logger, long jobId);

    [LoggerMessage(Level = LogLevel.Error, Message = "定时任务计算第一次触发时间失败，不调度 jobId={JobId} error={Error}")]
    private static partial void LogFirstFireFailed(ILogger logger, long jobId, string error);

    [LoggerMessage(Level = LogLevel.Information, Message = "定时任务没有下一次触发时间，不调度 jobId={JobId}")]
    private static partial void LogNoFirstFire(ILogger logger, long jobId);

    [LoggerMessage(Level = LogLevel.Error, Message = "定时任务计算下一次触发时间失败，停止调度 jobId={JobId} error={Error}")]
    private static partial void LogNextFireFailed(ILogger logger, long jobId, string error);

    [LoggerMessage(Level = LogLevel.Information, Message = "定时任务没有下一次触发时间，停止调度 jobId={JobId}")]
    private static partial void LogNoNextFire(ILogger logger, long jobId);

    [LoggerMessage(Level = LogLevel.Error, Message = "创建定时任务日志失败 jobId={JobId} type={Type}")]
    private static partial void LogCreateFailed(ILogger logger, long jobId, string type);

    [LoggerMessage(Level = LogLevel.Warning,
        Message = "定时任务执行失败 jobId={JobId} handler={Handler} executeIndex={ExecuteIndex} type={Type} rootCause={RootCause}")]
    private static partial void LogFailed(ILogger logger, long jobId, string handler, int executeIndex, string type, string rootCause);

    [LoggerMessage(Level = LogLevel.Error, Message = "记录定时任务执行日志失败 jobId={JobId} logId={LogId} success={Success} type={Type}")]
    private static partial void LogUpdateFailed(ILogger logger, long jobId, long logId, bool success, string type);

    [LoggerMessage(Level = LogLevel.Error, Message = "定时任务执行异常退出 jobId={JobId} type={Type}")]
    private static partial void LogExecuteBroken(ILogger logger, long jobId, string type);

    [LoggerMessage(Level = LogLevel.Warning, Message = "停止调度：取消后仍有处理器未结束，不再等待")]
    private static partial void LogStopGraceExpired(ILogger logger);
}

/// <summary>
/// 处理器未登记。消息照 Java <c>getRootCauseMessage(NoSuchBeanDefinitionException)</c>，执行日志的结果取这条消息。
/// </summary>
internal sealed class JobHandlerNotFoundException(string handlerName)
    : InvalidOperationException($"NoSuchBeanDefinitionException: No bean named '{handlerName}' available");
