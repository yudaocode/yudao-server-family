<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\config\YudaoConfig;
use app\framework\redis\RedisConnection;
use Channel\Client as ChannelClient;
use Psr\Log\LoggerInterface;
use Workerman\Timer;

/**
 * 调度进程里的时钟、对账与控制命令（Workerman 单个 Worker 的事件循环里运行，php/AGENTS.md 第 3 节、第 9 节「调度」）。
 *
 * - 时钟：每 TICK_SECONDS 回收结束的执行进程、让 JobScheduler 判断哪些任务到点，把要开始的执行交给 JobProcessSupervisor 拉起
 *   独立的执行进程。调度进程不运行处理器、不开业务事务，只读 infra_job；处理器阻塞只占它自己的执行进程。
 * - 对账：每 YUDAO_JOB_RECONCILE_INTERVAL（默认 1 秒）读一次 infra_job，按 JobReconciler 对齐增删改与启停；启动时第一次成功
 *   读库按启动规则对齐（读库失败时调度保持原状，下一轮重试，不会让进程退出）。
 * - 控制命令：订阅 Channel 的控制频道，手动触发排队或「同步」重建调度之后，在该请求的回执频道回一条确认（JobControlMessage）。
 * - 停止：先 standby（不再触发、不再开始执行，排队的手动触发丢弃），再通知执行进程不再开始新的尝试，等它们结束至多
 *   STANDBY_GRACE_SECONDS，之后 SIGTERM 再等至多 TERM_GRACE_SECONDS，仍不退出的 SIGKILL（JobProcessSupervisor::shutdown）。
 *   Workerman 主进程要给工作进程留出这么久（STOP_TIMEOUT_SECONDS，见 JobCommand）。
 *
 * 所有状态都是进程内的，不放进静态属性；任务定义每次从库里重新读，不跨任务保留租户、用户（任务没有租户上下文）。
 */
final class JobSchedulerRuntime
{
    public const float STANDBY_GRACE_SECONDS = 10.0;

    public const float TERM_GRACE_SECONDS = 3.0;

    /** Workerman 主进程发出停止信号后等工作进程退出的秒数：10 + 3 + 1（SIGKILL 后回收）+ 余量，再加主进程提前的 1 秒。 */
    public const int STOP_TIMEOUT_SECONDS = 20;

    private const float TICK_SECONDS = 0.1;

    private bool $aligned = false;

    private bool $loadFailing = false;

    private int|bool|null $tickTimer = null;

    private int|bool|null $reconcileTimer = null;

    private readonly ?RedisConnection $redis;

    /** @var array<string, JobLease> */
    private array $leases = [];

    private float $nextRenewal = 0;

    public function __construct(
        private readonly JobScheduler $scheduler,
        private readonly JobReconciler $reconciler,
        private readonly JobDefinitionSource $source,
        private readonly JobProcessSupervisor $supervisor,
        private readonly YudaoConfig $config,
        private readonly LoggerInterface $logger,
    ) {
        $this->redis = $config->jobClusterEnable ? new RedisConnection($config) : null;
    }

    public function start(): void
    {
        $this->reconcileOnce();
        $this->tickTimer = Timer::add(self::TICK_SECONDS, [$this, 'tick']);
        $this->reconcileTimer = Timer::add($this->config->jobReconcileIntervalMillis / 1000, [$this, 'reconcileOnce']);
        ChannelClient::$onConnect = [$this, 'onChannelConnect']; // @phpstan-ignore assign.propertyType
        ChannelClient::connect($this->config->channelHost, $this->config->channelPort);
        // workerman/channel 的注释把参数类型写成了不存在的 callback 类
        ChannelClient::on(JobControlMessage::CONTROL_CHANNEL, [$this, 'onControl']); // @phpstan-ignore argument.type
        $this->logger->info('定时任务调度进程已启动', [
            'reconcileMillis' => $this->config->jobReconcileIntervalMillis,
            'scheduled' => count($this->scheduler->scheduledIds()),
            'channel' => $this->config->channelHost . ':' . $this->config->channelPort,
        ]);
    }

    public function onChannelConnect(): void
    {
        $this->logger->info('定时任务调度进程已连接 Channel，控制频道已订阅', ['channel' => JobControlMessage::CONTROL_CHANNEL]);
    }

    /**
     * 时钟：回收结束的执行进程，开始到点的执行。
     */
    public function tick(): void
    {
        try {
            foreach ($this->supervisor->poll() as $handler) {
                $this->finish($handler);
            }
            if ($this->leases !== [] && microtime(true) >= $this->nextRenewal) {
                $this->nextRenewal = microtime(true) + 10;
                $this->renewLeases();
            }
            $claim = $this->redis === null ? null : $this->claim(...);
            foreach ($this->scheduler->tick($this->config->now(), $claim) as $execution) {
                $token = $this->leases[$execution->handlerName]->token ?? null;
                if (!$this->supervisor->start($execution, $token)) {
                    $this->finish($execution->handlerName);
                }
            }
        } catch (\Throwable $e) {
            $this->logger->error('定时任务时钟处理失败', ['error' => $e::class . ': ' . $e->getMessage()]);
        }
    }

    /** 认领后再读库，过期的候选留待下一轮对账更新。 */
    private function claim(JobDefinition $definition, ?int $planned): string
    {
        $handler = $definition->handlerName;
        try {
            assert($this->redis !== null);
            $lease = new JobLease($this->redis, $handler, bin2hex(random_bytes(16)));
            $status = $lease->claim($definition->id, $planned);
            if ($status !== 'ok') {
                return $status;
            }
            $accepted = false;
            try {
                $current = $this->source->find($definition->id);
                if ($this->scheduler->isRunning($handler) || $current === null
                    || $current->handlerName !== $handler || $current->handlerParam !== $definition->handlerParam
                    || ($planned !== null && (!$current->enabled || $current->signature() !== $definition->signature()))) {
                    return 'skip';
                }
                $this->leases[$handler] = $lease;
                $accepted = true;

                return 'ok';
            } finally {
                if (!$accepted) {
                    $lease->release();
                }
            }
        } catch (\Throwable $e) {
            $this->logger->error('集群任务认领失败', ['jobId' => $definition->id, 'error' => $e->getMessage()]);

            return 'skip';
        }
    }

    private function renewLeases(): void
    {
        foreach ($this->leases as $handler => $lease) {
            try {
                if ($lease->renew()) {
                    continue;
                }
            } catch (\Throwable $e) {
                $this->logger->error('集群任务续租失败', ['handler' => $handler, 'error' => $e->getMessage()]);
            }
            unset($this->leases[$handler]);
            $this->logger->warning('集群任务失去租约，终止执行进程', ['handler' => $handler]);
            $this->supervisor->terminate($handler);
        }
    }

    private function finish(string $handler): void
    {
        $this->scheduler->finished($handler);
        if (isset($this->leases[$handler])) {
            $lease = $this->leases[$handler];
            unset($this->leases[$handler]);
            try {
                $lease->release();
            } catch (\Throwable $e) {
                $this->logger->warning('集群任务释放租约失败', ['handler' => $handler, 'error' => $e->getMessage()]);
            }
        }
    }

    /**
     * 对账：读库并对齐调度；读库失败时保留当前调度。
     */
    public function reconcileOnce(): void
    {
        if ($this->scheduler->isStandby()) {
            return;
        }
        try {
            $rows = $this->source->loadAll();
            $now = $this->config->now();
            if ($this->aligned) {
                $this->reconciler->reconcile($rows, $now);
            } else {
                $count = $this->reconciler->startup($rows, $now);
                $this->aligned = true;
                $this->logger->info('定时任务调度已对齐（启动）', ['scheduled' => $count]);
            }
            if ($this->loadFailing) {
                $this->loadFailing = false;
                $this->logger->info('读取定时任务恢复');
            }
        } catch (\Throwable $e) {
            if (!$this->loadFailing) {
                $this->loadFailing = true;
                $this->logger->error('读取定时任务失败，保留当前调度，下一轮重试', ['error' => $e::class . ': ' . $e->getMessage()]);
            }
        }
    }

    /**
     * 控制频道的命令：接受（手动触发已排队、同步已完成）之后回一条确认；不合法的消息丢弃。
     */
    public function onControl(mixed $data): void
    {
        $request = JobControlMessage::parseRequest($data);
        if ($request === null) {
            $this->logger->warning('收到不合法的定时任务控制消息，已丢弃');

            return;
        }
        $requestId = $request['requestId'];
        if ($this->scheduler->isStandby()) {
            $this->reply($requestId, false, '定时任务调度进程正在停止');

            return;
        }
        if ($request['type'] === JobControlMessage::TYPE_TRIGGER) {
            // 同一 Channel 可能有多个订阅者；一个手动请求只允许一个调度进程接收。
            if ($this->redis !== null) {
                try {
                    if (!$this->redis->run(static fn(\Redis $client): bool => $client->set('job:trigger:' . $requestId, '1', ['nx', 'ex' => 30]) === true)) {
                        return;
                    }
                } catch (\Throwable $e) {
                    $this->logger->error('集群手动触发认领失败', ['error' => $e->getMessage()]);
                    $this->reply($requestId, false, '定时任务调度失败，请稍后重试');

                    return;
                }
            }
            $accepted = $this->scheduler->trigger(new JobDefinition(
                $request['jobId'],
                $request['handlerName'],
                $request['handlerParam'],
                '',
                0,
                0,
            ));
            $this->logger->info('收到手动触发', ['jobId' => $request['jobId'], 'handler' => $request['handlerName'], 'accepted' => $accepted]);
            $this->reply($requestId, $accepted, $accepted ? '' : '定时任务调度进程正在停止');
            $this->tick();

            return;
        }
        try {
            $count = $this->reconciler->sync($this->source->loadAll(), $this->config->now());
            $this->aligned = true;
            $this->logger->info('[syncJob][同步完成]', ['scheduled' => $count]);
            $this->reply($requestId, true, '');
        } catch (\Throwable $e) {
            $this->logger->error('同步定时任务失败', ['error' => $e::class . ': ' . $e->getMessage()]);
            $this->reply($requestId, false, '定时任务同步失败，请稍后重试');
        }
    }

    /**
     * 停止（Workerman 工作进程的 onWorkerStop）：阻塞至多 STANDBY_GRACE_SECONDS + TERM_GRACE_SECONDS + 1 秒。
     */
    public function stop(): void
    {
        $this->scheduler->standby();
        foreach ([$this->tickTimer, $this->reconcileTimer] as $timer) {
            if (is_int($timer)) {
                Timer::del($timer);
            }
        }
        $this->logger->info('停止调度：不再触发，等待执行进程结束', ['running' => $this->supervisor->count()]);
        foreach ($this->supervisor->shutdown(self::STANDBY_GRACE_SECONDS, self::TERM_GRACE_SECONDS) as $handler) {
            $this->finish($handler);
        }
        $this->logger->info('定时任务调度进程已停止');
    }

    private function reply(string $requestId, bool $ok, string $message): void
    {
        try {
            ChannelClient::publish(JobControlMessage::ackChannel($requestId), JobControlMessage::reply($requestId, $ok, $message));
        } catch (\Throwable $e) {
            $this->logger->error('定时任务控制命令的回执发送失败', ['error' => $e::class . ': ' . $e->getMessage()]);
        }
    }
}
