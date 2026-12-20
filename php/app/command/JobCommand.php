<?php

declare(strict_types=1);

namespace app\command;

use app\framework\config\LoggerFactory;
use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\db\SequenceCheck;
use app\framework\job\JobHandlerRegistry;
use app\framework\job\JobProcessSupervisor;
use app\framework\job\JobReconciler;
use app\framework\job\JobScheduler;
use app\framework\job\JobSchedulerRuntime;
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
 * 数据库连接断开后由 ThinkORM 重连（调度进程只读 infra_job，不开事务）。停止（SIGTERM、SIGINT、SIGQUIT）见 JobSchedulerRuntime::stop；
 * 前台运行时 Workerman 主进程收到信号后延后 1 秒才转给工作进程，这 1 秒里到点的执行照常开始，随后按停止流程结束。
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
        self::checkSequences($config, $logger);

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
            // SIGQUIT 是 Workerman 的优雅停止（也是 PHP 镜像的默认 StopSignal，docker stop 发它）：工作进程要等本进程的连接数归零
            // 才退出，而 Channel 客户端的连接断开后会自动重连、不会归零，进程就一直挂着直到被 SIGKILL（容器退出码 137）。
            // 执行进程已在 stop() 里结束，这里直接退出，与 SIGTERM、SIGINT 相同
            if (Worker::getGracefulStop()) {
                exit(0);
            }
        };

        // Workerman 从全局 $argv 读取启动命令；think 的命令行参数不能交给它
        $GLOBALS['argv'] = [$GLOBALS['argv'][0] ?? 'think', 'start'];
        Worker::runAll();

        return 0;
    }

    /**
     * 启动诊断（只读）：PostgreSQL 序列落后于已用编号或判断不了时记警告、照常启动（同 `yudao:db-check`，Java 用同一份数据也会在写入时
     * 如实报错、不会写坏数据）；检查本身失败（库连不上等）只记警告，之后由对账按原样重试连接。
     */
    private static function checkSequences(YudaoConfig $config, LoggerInterface $logger): void
    {
        $conn = null;
        try {
            $conn = ConnectionFactory::connect($config);
            foreach (SequenceCheck::inspect($conn) as $item) {
                if ($item['lagging'] || SequenceCheck::undetermined($item)) {
                    $logger->warning('[db] ' . SequenceCheck::describe($item));
                }
            }
        } catch (\Throwable $e) {
            $logger->warning('[db] 启动时检查 PostgreSQL 序列失败，跳过', ['exception' => $e::class, 'message' => $e->getMessage()]);
        } finally {
            // 检查失败时也断开这条只读连接，不留到进程结束（33144e8 PHP 执行清单 R1-GLM-02：异常路径每次多留一条）
            $conn?->close();
        }
    }
}
