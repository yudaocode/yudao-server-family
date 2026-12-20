namespace Yudao.UnitTests;

/// <summary>
/// 手动推进的时钟：时间只在 <see cref="Advance"/> 时前进，到期的计时器在推进时依次触发。记录每个计时器的创建顺序与到期时刻，用例据此确认
/// 被测代码在某一时刻定下的截止时间。
/// </summary>
internal sealed class ManualTime : TimeProvider
{
    private readonly Lock _lock = new();
    private readonly List<ManualTimer> _timers = [];
    private long _ticks;

    public override long TimestampFrequency => TimeSpan.TicksPerSecond;

    public override long GetTimestamp()
    {
        lock (_lock)
        {
            return _ticks;
        }
    }

    public override DateTimeOffset GetUtcNow() => new DateTimeOffset(2026, 12, 15, 0, 0, 0, TimeSpan.Zero) + Elapsed;

    /// <summary>自创建起推进过的时长。</summary>
    public TimeSpan Elapsed => TimeSpan.FromTicks(GetTimestamp());

    public override ITimer CreateTimer(TimerCallback callback, object? state, TimeSpan dueTime, TimeSpan period)
    {
        // 先在锁内定下到期时刻再登记：等待方（WaitForPendingTimerAsync）与 Advance 都在同一把锁里读集合，看到的计时器已经初始化
        var timer = new ManualTimer(this, callback, state);
        lock (_lock)
        {
            timer.SetLocked(dueTime, period);
            _timers.Add(timer);
        }
        return timer;
    }

    /// <summary>推进时间，并按到期先后触发到期的计时器（回调在锁外执行）。</summary>
    public void Advance(TimeSpan by)
    {
        while (true)
        {
            ManualTimer? next;
            lock (_lock)
            {
                var target = _ticks + by.Ticks;
                next = _timers.Where(t => t.DueTicks is { } due && due <= target).MinBy(t => t.DueTicks);
                if (next is null)
                {
                    _ticks = target;
                    return;
                }
                by -= TimeSpan.FromTicks(next.DueTicks!.Value - _ticks);
                _ticks = next.DueTicks!.Value;
                next.Fired();
            }
            next.Invoke();
        }
    }

    /// <summary>
    /// 等到序号（从 1 起，按创建顺序）大于 <paramref name="after"/> 的计时器里有仍在等待的（已启动、未触发、未释放），返回其中最新创建的一个的序号与
    /// 第一次定下的到期时刻（自时钟创建起）。用例按状态而不是按序号选计时器：被测代码每次底层读写各建一个计时器，读几次取决于 TCP 把数据分成几段，
    /// 序号因此不固定；而在服务端停住、被测代码等数据时，等待中的就是这次读取的计时器。
    /// </summary>
    public async Task<(int Index, TimeSpan? FirstDue)> WaitForPendingTimerAsync(int after, CancellationToken cancellationToken)
    {
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        limit.CancelAfter(TimeSpan.FromSeconds(10));
        while (true)
        {
            lock (_lock)
            {
                for (var index = _timers.Count; index > after; index--)
                {
                    if (_timers[index - 1].DueTicks is not null)
                    {
                        return (index, _timers[index - 1].FirstDue);
                    }
                }
            }
            await Task.Delay(2, limit.Token);
        }
    }

    private sealed class ManualTimer(ManualTime owner, TimerCallback callback, object? state) : ITimer
    {
        private long _period = -1;

        /// <summary>下一次到期的时刻（tick），null 为未启动、已触发或已释放。</summary>
        public long? DueTicks { get; private set; }

        /// <summary>第一次启动时定下的到期时刻。</summary>
        public TimeSpan? FirstDue { get; private set; }

        public bool Change(TimeSpan dueTime, TimeSpan period)
        {
            lock (owner._lock)
            {
                SetLocked(dueTime, period);
            }
            return true;
        }

        /// <summary>在锁内调用：按当前时刻定下到期时刻与周期，第一次启动时记下 <see cref="FirstDue"/>。</summary>
        public void SetLocked(TimeSpan dueTime, TimeSpan period)
        {
            DueTicks = dueTime == Timeout.InfiniteTimeSpan ? null : owner._ticks + dueTime.Ticks;
            _period = period == Timeout.InfiniteTimeSpan ? -1 : period.Ticks;
            if (FirstDue is null && DueTicks is { } due)
            {
                FirstDue = TimeSpan.FromTicks(due);
            }
        }

        /// <summary>在锁内调用：周期计时器排下一次，否则停止。</summary>
        public void Fired() => DueTicks = _period > 0 ? DueTicks + _period : null;

        public void Invoke() => callback(state);

        public void Dispose()
        {
            lock (owner._lock)
            {
                DueTicks = null;
            }
        }

        public ValueTask DisposeAsync()
        {
            Dispose();
            return ValueTask.CompletedTask;
        }
    }
}
