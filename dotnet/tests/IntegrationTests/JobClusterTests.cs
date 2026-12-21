using Xunit;
using Yudao.Framework.Job;

namespace Yudao.IntegrationTests;

/// <summary>独立 Redis 上验证忙时仍记计划、手动触发独立及失锁后的所有权。</summary>
public sealed class JobClusterTests(ServerFixture fixture)
{
    [Fact]
    public async Task BusyFireIsConsumedAndLostOwnerCannotReleaseANewerLease()
    {
        var db = fixture.Redis.GetDatabase();
        var job = new JobDefinition(1, Guid.NewGuid().ToString("N"), null, "* * * * * ?", 0, 0);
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
                Assert.True(await manual.RenewAsync());
                await db.StringSetAsync(prefix + "lock", "other", TimeSpan.FromSeconds(30));
                Assert.False(await manual.RenewAsync());
                Assert.True(manual.Token.IsCancellationRequested);
            }
            Assert.Equal("other", (string?)await db.StringGetAsync(prefix + "lock"));
            await db.KeyDeleteAsync(prefix + "lock");
            await using var late = new JobLease(db, job, Http.Ct);
            Assert.Equal("duplicate", await late.ClaimAsync(fire));
        }
        finally
        {
            await db.KeyDeleteAsync(prefix + "lock");
            await db.KeyDeleteAsync(prefix + "1:last");
        }
    }
}
