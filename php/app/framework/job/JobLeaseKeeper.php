<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\redis\RedisConnection;
use Psr\Log\LoggerInterface;

/**
 * 调度进程持有的执行锁：认领、每 10 秒续租、释放。
 *
 * 续租返回 false 是锁已经丢失，马上终止执行进程。Redis 故障时无法确认，但上次确认的租期还没到，别的实例拿不到锁：
 * 每秒重试，剩余租期不足 STOP_MARGIN_SECONDS 仍没有确认时按失锁处理，留出 SIGTERM、SIGKILL 的时间，让执行进程在租期内退出。
 */
final class JobLeaseKeeper
{
    private const float RENEW_SECONDS = 10.0;

    private const float RETRY_SECONDS = 1.0;

    private const float STOP_MARGIN_SECONDS = 10.0;

    /** @var array<string, array{lease: JobLease, expiresAt: float}> 处理器名 → 租约与到期时刻 */
    private array $leases = [];

    private float $nextRenewal = 0.0;

    /** Redis 故障后在这个时刻之前不再访问，避免一次时钟处理里逐个等待连接超时。 */
    private float $unavailableUntil = 0.0;

    /** @var \Closure(): float 单调时钟（秒） */
    private readonly \Closure $clock;

    /**
     * @param (\Closure(): float)|null $clock 测试注入
     */
    public function __construct(
        private readonly RedisConnection $redis,
        private readonly LoggerInterface $logger,
        ?\Closure $clock = null,
    ) {
        $this->clock = $clock ?? static fn(): float => hrtime(true) / 1e9;
    }

    /**
     * 认领并记下租约，返回值同 JobLease::claim；Redis 故障时返回 error，不降级为无锁执行。
     */
    public function claim(string $handler, int $jobId, ?int $planned): string
    {
        $begin = ($this->clock)();
        if ($begin < $this->unavailableUntil) {
            return 'error';
        }
        $lease = new JobLease($this->redis, $handler, bin2hex(random_bytes(16)));
        try {
            $status = $lease->claim($jobId, $planned);
        } catch (\Throwable $e) {
            $this->unavailable();
            $this->logger->error('集群任务认领失败', ['jobId' => $jobId, 'error' => $e->getMessage()]);

            return 'error';
        }
        if ($status === 'ok') {
            // 租期从发出请求前算起，只会比 Redis 里的早到期
            $this->leases[$handler] = ['lease' => $lease, 'expiresAt' => $begin + JobLease::TTL_MILLIS / 1000];
            $this->nextRenewal = min($this->nextRenewal, $begin + self::RENEW_SECONDS);
        }

        return $status;
    }

    public function token(string $handler): ?string
    {
        return ($this->leases[$handler]['lease'] ?? null)?->token;
    }

    /**
     * 到时间就续租，返回不能再确认持锁的处理器名，调用方终止它们的执行进程。
     *
     * @phpstan-impure
     * @return list<string>
     */
    public function renew(): array
    {
        $now = ($this->clock)();
        if ($this->leases === [] || $now < $this->nextRenewal) {
            return [];
        }
        $this->nextRenewal = $now + self::RENEW_SECONDS;
        $lost = [];
        $reachable = true;
        foreach ($this->leases as $handler => ['lease' => $lease]) {
            $begin = ($this->clock)();
            try {
                if ($reachable) {
                    if ($lease->renew()) {
                        $this->leases[$handler]['expiresAt'] = $begin + JobLease::TTL_MILLIS / 1000;
                    } else {
                        $lost[] = $handler;
                    }
                    continue;
                }
            } catch (\Throwable $e) {
                $reachable = false;
                $this->unavailable();
                $this->logger->error('集群任务续租失败', ['handler' => $handler, 'error' => $e->getMessage()]);
            }
            $now = ($this->clock)();
            $this->nextRenewal = $now + self::RETRY_SECONDS;
            if ($this->leases[$handler]['expiresAt'] - $now <= self::STOP_MARGIN_SECONDS) {
                $lost[] = $handler;
            }
        }
        foreach ($lost as $handler) {
            unset($this->leases[$handler]);
        }

        return $lost;
    }

    /** 执行结束后释放；释放失败只记日志，锁到期后自动失效。 */
    public function release(string $handler): void
    {
        if (!isset($this->leases[$handler])) {
            return;
        }
        $lease = $this->leases[$handler]['lease'];
        unset($this->leases[$handler]);
        try {
            $lease->release();
        } catch (\Throwable $e) {
            $this->unavailable();
            $this->logger->warning('集群任务释放租约失败', ['handler' => $handler, 'error' => $e->getMessage()]);
        }
    }

    private function unavailable(): void
    {
        $this->unavailableUntil = ($this->clock)() + self::RETRY_SECONDS;
    }
}
