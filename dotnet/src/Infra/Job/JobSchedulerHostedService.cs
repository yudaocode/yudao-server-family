using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Yudao.Framework.Job;

namespace Yudao.Module.Infra.Job;

/// <summary>
/// 调度的启动与停机。启动：读 infra_job，只调度处理器已登记的开启任务（Web 服务器在它之后启动，监听前调度已就绪）。
/// 停机顺序（对照 Spring 按 SmartLifecycle 阶段从高到低停止：<c>SchedulerFactoryBean</c>（phase <c>Integer.MAX_VALUE</c>，stop() 调用
/// Quartz standby）先于 <c>WebServerGracefulShutdownLifecycle</c>，之后才销毁 Bean（Quartz shutdown(true)））：收到停止信号后先
/// <see cref="JobScheduler.Standby"/>（<c>ApplicationStopping</c>，早于 Kestrel 排空 HTTP：不再触发、不再开始新的尝试、不再登记调度，
/// 正在执行的处理器继续），HTTP 排空后本服务的 <see cref="StopAsync"/> 等处理器结束（至多 10 秒，到期取消处理器的令牌，再至多等 3 秒写完日志）。
/// 本服务在 Web 服务器之前注册，所以 .NET 主机按注册的逆序停止时它晚于 Web 服务器。
/// </summary>
internal sealed partial class JobSchedulerHostedService(JobService jobService, JobScheduler scheduler, IHostApplicationLifetime lifetime,
    ILogger<JobSchedulerHostedService> logger, JobCluster? cluster = null) : IHostedService
{
    /// <summary>等处理器结束的时限，到期取消处理器的令牌。</summary>
    internal static readonly TimeSpan StopTimeout = TimeSpan.FromSeconds(10);

    public async Task StartAsync(CancellationToken cancellationToken)
    {
        lifetime.ApplicationStopping.Register(() =>
        {
            scheduler.Standby();
            LogStandby(logger);
        });
        if (cluster is not null)
        {
            scheduler.EnableCluster(cluster, jobService.IsCurrentAsync, jobService.RefreshAsync);
        }
        await jobService.StartAsync(cancellationToken).ConfigureAwait(false);
    }

    public async Task StopAsync(CancellationToken cancellationToken)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(StopTimeout);
        var finished = await scheduler.StopAsync(timeout.Token).ConfigureAwait(false);
        if (finished)
        {
            LogStopped(logger);
        }
        else
        {
            LogStopTimeout(logger);
        }
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "[stop] 调度器已停止接受触发（STANDBY）")]
    private static partial void LogStandby(ILogger logger);

    [LoggerMessage(Level = LogLevel.Information, Message = "[stop] 定时任务的处理器已全部结束")]
    private static partial void LogStopped(ILogger logger);

    [LoggerMessage(Level = LogLevel.Warning, Message = "[stop] 停止服务时仍有定时任务的处理器在执行，不再等待")]
    private static partial void LogStopTimeout(ILogger logger);
}
