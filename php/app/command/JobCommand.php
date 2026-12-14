<?php

declare(strict_types=1);

namespace app\command;

use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\job\JobHandlerRegistry;
use app\framework\job\JobProcessSupervisor;
use app\framework\job\JobReconciler;
use app\framework\job\JobScheduler;
use app\framework\job\JobSchedulerRuntime;
use app\framework\log\LoggerFactory;
use app\infra\job\JobDefinitions;
use Psr\Log\LoggerInterface;
use think\console\Command;
use think\console\Input;
use think\console\Output;
use think\db\ConnectionInterface;
use Workerman\Worker;

/**
 * 定时任务调度进程：`php think yudao:job`，前台运行（容器的主进程）。整个部署只起一个（本地模式，php/AGENTS.md 第 3 节）。
 *
 * 一个 Workerman 主进程下一个工作进程，里面是时钟、对账与控制命令（JobSchedulerRuntime）；处理器在它拉起的独立执行进程
 * （`yudao:job-run`）里运行。控制命令走 Channel 服务（YUDAO_CHANNEL_HOST:YUDAO_CHANNEL_PORT，由推送网关进程承载），
 * 数据库连接断开后由 ThinkORM 重连（调度进程只读 infra_job，不开事务）。停止（SIGTERM、SIGINT）见 JobSchedulerRuntime::stop。
 */
final class JobCommand extends Command
{
    protected function configure(): void
    {
        $this->setName('yudao:job')->setDescription('启动定时任务调度进程（时钟、对账、控制命令；处理器在独立的执行进程里运行）');
    }

    protected function execute(Input $input, Output $output): int
    {
        $config = $this->app->make(YudaoConfig::class);
        assert($config instanceof YudaoConfig);
        $logger = LoggerFactory::create('job', $config->logLevel);
        $this->app->instance(LoggerInterface::class, $logger);
        $this->app->bind(ConnectionInterface::class, static fn(YudaoConfig $c): ConnectionInterface => ConnectionFactory::connect($c, true));

        $runtime = sys_get_temp_dir() . DIRECTORY_SEPARATOR;
        Worker::$pidFile = $runtime . 'yudao-job.pid';
        Worker::$logFile = $runtime . 'yudao-job-workerman.log';
        // 主进程发停止信号后给工作进程这么久才 SIGKILL：工作进程要等执行进程结束（至多 10 + 3 秒）
        Worker::$stopTimeout = JobSchedulerRuntime::STOP_TIMEOUT_SECONDS;

        $worker = new Worker();
        $worker->name = 'JobScheduler';
        $worker->count = 1;
        $scheduler = null;
        $worker->onWorkerStart = function () use ($config, $logger, &$scheduler): void {
            $registry = $this->app->make(JobHandlerRegistry::class);
            assert($registry instanceof JobHandlerRegistry);
            $source = $this->app->make(JobDefinitions::class);
            assert($source instanceof JobDefinitions);
            $zone = $config->zone();
            $jobScheduler = new JobScheduler($zone, $logger);
            $root = $this->app->getRootPath();
            $scheduler = new JobSchedulerRuntime(
                $jobScheduler,
                new JobReconciler($jobScheduler, $registry, $zone, $logger),
                $source,
                new JobProcessSupervisor([PHP_BINARY, $root . 'think', 'yudao:job-run'], $root, $logger),
                $config,
                $logger,
            );
            $scheduler->start();
        };
        $worker->onWorkerStop = static function () use (&$scheduler): void {
            if ($scheduler instanceof JobSchedulerRuntime) {
                $scheduler->stop();
            }
        };

        // Workerman 从全局 $argv 读取启动命令；think 的命令行参数不能交给它
        $GLOBALS['argv'] = [$GLOBALS['argv'][0] ?? 'think', 'start'];
        Worker::runAll();

        return 0;
    }
}
