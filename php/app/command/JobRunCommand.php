<?php

declare(strict_types=1);

namespace app\command;

use app\framework\config\LoggerFactory;
use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\job\JobExecution;
use app\framework\job\JobExecutor;
use app\framework\job\JobHandlerRegistry;
use app\framework\job\JobLease;
use app\framework\redis\RedisConnection;
use app\infra\job\JobLogService;
use Psr\Log\LoggerInterface;
use think\console\Command;
use think\console\Input;
use think\console\Output;
use think\db\ConnectionInterface;

/**
 * 定时任务的执行进程：`php think yudao:job-run`，由调度进程（`yudao:job`）按次拉起，不是给人直接运行的。
 *
 * 从标准输入读一份执行描述（JobExecution 的 JSON），自己建数据库连接，完成一次执行（写日志、运行处理器、Cron 触发的重试，
 * JobExecutor）后退出：处理器的业务事务、提交后的推送都在这里完成，调度进程不参与。退出码 0 表示执行流程走完（处理器失败
 * 记在执行日志里，不是退出码），1 表示执行描述不合法。信号：SIGUSR1 不再开始新的尝试（调度进程停止的第一步），SIGTERM、
 * SIGINT 另外中断运行中的处理器、让结果记为失败。
 */
final class JobRunCommand extends Command
{
    protected function configure(): void
    {
        $this->setName('yudao:job-run')->setDescription('执行一次定时任务（由 yudao:job 拉起，从标准输入读取执行描述）');
    }

    protected function execute(Input $input, Output $output): int
    {
        $config = $this->app->make(YudaoConfig::class);
        assert($config instanceof YudaoConfig);
        $logger = LoggerFactory::create('job-run', $config->logLevel);
        $this->app->instance(LoggerInterface::class, $logger);
        $this->app->bind(ConnectionInterface::class, static fn(YudaoConfig $c): ConnectionInterface => ConnectionFactory::connect($c, true));

        $raw = stream_get_contents(STDIN);
        try {
            $execution = JobExecution::fromJson($raw === false ? '' : $raw);
        } catch (\InvalidArgumentException $e) {
            $logger->error('定时任务执行描述不合法', ['error' => $e->getMessage()]);

            return 1;
        }
        $registry = $this->app->make(JobHandlerRegistry::class);
        assert($registry instanceof JobHandlerRegistry);
        $logs = $this->app->make(JobLogService::class);
        assert($logs instanceof JobLogService);
        $executor = new JobExecutor($registry, $logs, $logger, static fn(): \DateTimeImmutable => $config->now());

        pcntl_async_signals(true);
        pcntl_signal(SIGUSR1, static function () use ($executor): void {
            $executor->requestStandby();
        });
        $terminate = static function () use ($executor): void {
            $executor->requestTerminate();
        };
        pcntl_signal(SIGTERM, $terminate);
        pcntl_signal(SIGINT, $terminate);

        $lease = null;
        if ($config->jobClusterEnable) {
            $token = $execution->leaseToken ?? throw new \RuntimeException('集群执行缺少租约令牌');
            $lease = new JobLease(new RedisConnection($config), $execution->handlerName, $token);
        }
        $executor->run($execution, $lease);

        return 0;
    }
}
