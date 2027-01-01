using Microsoft.Extensions.Logging.Abstractions;
using Npgsql;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Job;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.Enums;
using Yudao.Module.Infra.Job;

namespace Yudao.UnitTests.Job;

/// <summary>
/// <see cref="JobService"/> 不碰库就能核对的部分：校验顺序（先于任何读写）、下一次触发的计算、写库错误的分类、清理任务的 SQL。
/// 读写库的路径由集成测试与 E2E 覆盖。
/// </summary>
public class JobServiceTests
{
    private sealed class NoopLogs : IJobLogSink
    {
        public Task<long> CreateJobLogAsync(long jobId, DateTimeOffset beginTime, string handlerName, string? handlerParam, int executeIndex,
            CancellationToken cancellationToken) => Task.FromResult(1L);

        public Task UpdateJobLogResultAsync(long logId, DateTimeOffset endTime, int duration, bool success, string? result,
            CancellationToken cancellationToken) => Task.CompletedTask;
    }

    private static JobService NewService(ManualTime? time = null)
    {
        var provider = time ?? new ManualTime();
        var zone = TimeZoneInfo.Utc;
        var scheduler = new JobScheduler([], new NoopLogs(), zone, NullLogger<JobScheduler>.Instance, provider);
        // 连接串不会被用到：这里的用例都在读写库之前结束
        return new JobService(new DbFactory("Server=127.0.0.1;Database=none"), new AppClock(zone, provider), scheduler,
            null!, NullLogger<JobService>.Instance);
    }

    private static JobSaveReqVO Request(string cron) => new()
    {
        Name = "n",
        HandlerName = "h",
        CronExpression = cron,
        RetryCount = 0,
        RetryInterval = 0,
    };

    [Fact]
    public void CreateRejectsInvalidCronBeforeAnyDbAccess()
    {
        using var service = NewService();
        var error = Assert.Throws<ServiceException>(() => { _ = service.CreateJobAsync(null, Request("not a cron"), CancellationToken.None); });
        Assert.Equal(ErrorCodeConstants.JobCronExpressionValid.Code, error.Code);
        Assert.Equal("CRON 表达式不正确", error.Message);
    }

    [Fact]
    public void UpdateRejectsInvalidCronBeforeAnyDbAccess()
    {
        using var service = NewService();
        var request = Request("not a cron");
        request.Id = 1;
        var error = Assert.Throws<ServiceException>(() => { _ = service.UpdateJobAsync(null, request, CancellationToken.None); });
        Assert.Equal(ErrorCodeConstants.JobCronExpressionValid.Code, error.Code);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(3)]
    [InlineData(-1)]
    public void UpdateStatusOnlyAcceptsNormalOrStop(int status)
    {
        using var service = NewService();
        var error = Assert.Throws<ServiceException>(() => { _ = service.UpdateJobStatusAsync(null, 1, status, CancellationToken.None); });
        Assert.Equal(ErrorCodeConstants.JobChangeStatusInvalid.Code, error.Code);
    }

    [Fact]
    public void DeleteListWithoutIdsIsSystemError()
    {
        using var service = NewService();
        Assert.Throws<InvalidOperationException>(() => { _ = service.DeleteJobListAsync(null, new LongList([], -1), CancellationToken.None); });
    }

    [Fact]
    public async Task DeleteListWithOnlyNullMemberDoesNothing()
    {
        using var service = NewService();
        await service.DeleteJobListAsync(null, new LongList([], 0), CancellationToken.None);
    }

    [Fact]
    public async Task CanceledTokenFailsBeforeLockedWork()
    {
        using var service = NewService();
        using var canceled = new CancellationTokenSource();
        await canceled.CancelAsync();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => service.TriggerJobAsync(1, canceled.Token));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => service.SyncJobAsync(canceled.Token));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => service.DeleteJobAsync(null, 1, canceled.Token));
    }

    [Fact]
    public void NextTimesStepsByCronFromNow()
    {
        using var service = NewService(); // 手动时钟固定在 2026-12-15T00:00:00Z
        var times = service.NextTimes("0 0 12 * * ?", 5);
        Assert.Equal(5, times.Count);
        Assert.Equal(new DateTime(2026, 12, 15, 12, 0, 0), times[0]);
        for (var i = 1; i < times.Count; i++)
        {
            Assert.Equal(TimeSpan.FromDays(1), times[i] - times[i - 1]);
        }
    }

    [Fact]
    public void NextTimesStopsWhenExhausted()
    {
        using var service = NewService();
        Assert.Equal([new DateTime(2027, 1, 1)], service.NextTimes("0 0 0 1 1 ? 2027", 5));
    }

    [Fact]
    public void NextTimesZeroCountIsEmpty() => Assert.Empty(NewServiceNextTimes("0 0 12 * * ?", 0));

    [Theory]
    [InlineData("0 0 12 * * ?", -1)]
    [InlineData("bad", 5)]
    public void NextTimesRejectsBadArguments(string expression, int count)
    {
        using var service = NewService();
        Assert.Throws<InvalidOperationException>(() => service.NextTimes(expression, count));
    }

    [Theory]
    [InlineData(10_000)]
    [InlineData(10_001)]
    public void NextTimesAllowsCountAboveTenThousand(int count)
    {
        using var service = NewService();
        Assert.Equal(count, service.NextTimes("0/1 * * * * ?", count).Count);
    }

    [Fact]
    public void ValidateWillFireRejectsPastSchedule()
    {
        using var service = NewService();
        Assert.Throws<InvalidOperationException>(() => service.ValidateWillFire("0 0 0 1 1 ? 2000"));
        var plan = service.ValidateWillFire("0 0 12 * * ?");
        Assert.Equal(new DateTimeOffset(2026, 12, 15, 12, 0, 0, TimeSpan.Zero), plan.First);
    }

    /// <summary>第一次触发含当前这一秒（手动时钟固定在 2026-12-15T00:00:00Z），上一秒的不算。</summary>
    [Fact]
    public void FirstFireIncludesTheCurrentSecond()
    {
        using var service = NewService();
        var now = new DateTimeOffset(2026, 12, 15, 0, 0, 0, TimeSpan.Zero);
        Assert.Equal(now, service.ValidateWillFire("* * * * * ?").First);
        Assert.Equal(now, service.ValidateWillFire("0 0 0 15 12 ? 2026").First);
        Assert.Throws<InvalidOperationException>(() => service.ValidateWillFire("59 59 23 14 12 ? 2026"));
    }

    private static List<DateTime> NewServiceNextTimes(string expression, int count)
    {
        using var service = NewService();
        return service.NextTimes(expression, count);
    }

    [Fact]
    public void ServerErrorsAreNotWritten()
    {
        var server = new PostgresException("duplicate key", "ERROR", "ERROR", "23505");
        Assert.True(JobWriteErrors.IsNotWritten(server));
        Assert.True(JobWriteErrors.IsNotWritten(new InvalidOperationException("wrap", new InvalidOperationException("wrap2", server))));
    }

    [Theory]
    [InlineData(2627, 14, true)]
    [InlineData(1222, 16, true)]
    [InlineData(-2, 11, false)]
    [InlineData(10054, 20, false)]
    [InlineData(0, 20, false)]
    public void SqlServerErrorsByNumberAndSeverity(int number, byte severity, bool rejected) =>
        Assert.Equal(rejected, JobWriteErrors.IsSqlServerRejection(number, severity));

    [Fact]
    public void ClientSideErrorsMayHaveBeenWritten()
    {
        Assert.False(JobWriteErrors.IsNotWritten(null));
        Assert.False(JobWriteErrors.IsNotWritten(new TimeoutException("timeout")));
        Assert.False(JobWriteErrors.IsNotWritten(new InvalidOperationException("x", new IOException("reset"))));
    }

    [Fact]
    public void CleanDeleteSqlFollowsDialect()
    {
        Assert.Equal("DELETE FROM t WHERE c < @before LIMIT @limit", CleanQueries.DeleteBatchSql(DbDialect.MySql, "t", "c"));
        Assert.Equal("DELETE FROM t WHERE id IN (SELECT id FROM t WHERE c < @before LIMIT @limit)",
            CleanQueries.DeleteBatchSql(DbDialect.PostgreSql, "t", "c"));
        Assert.Equal("DELETE TOP (@limit) FROM t WHERE c < @before", CleanQueries.DeleteBatchSql(DbDialect.SqlServer, "t", "c"));
    }
}
