<?php

declare(strict_types=1);

namespace app\system\job;

use app\framework\job\JobHandler;
use app\framework\job\JobTerminatedException;
use app\framework\job\RootCauseMessage;
use app\framework\tenant\TenantScope;
use app\framework\web\json\Json;
use app\system\tenant\TenantRepository;
use app\system\user\AdminUserRepository;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * Java DemoJob（@TenantJob，TenantJobAspect）：逐个租户统计用户数量，结果是「租户编号 → 用户数量：N」的 JSON 对象。
 *
 * - 租户取全部未删除的（TenantServiceImpl#getTenantIdList，含停用与过期的），每次查库（Java 缓存 1 分钟）；没有租户时
 *   返回 null（日志的结果不写）。
 * - 用户按租户、不套数据权限（调度线程没有登录用户）。某个租户出错时该租户的值是 getRootCauseMessage 的文案，别的
 *   租户照常；执行进程的终止（JobTerminatedException）不按单个租户处理，直接向外抛出、不再统计后续租户。
 * - 与 Java 的差异（同 Go）：各租户按编号升序依次执行（Java parallelStream 并行）；键的顺序按 ConcurrentHashMap 依次
 *   放入后的遍历顺序（ConcurrentHashMapOrder），Java 的桶内顺序取决于并行写入的先后。
 */
final class DemoJob implements JobHandler
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly TenantRepository $tenants,
        private readonly AdminUserRepository $users,
        private readonly LoggerInterface $logger,
    ) {}

    public function name(): string
    {
        return 'demoJob';
    }

    public function execute(?string $param): ?string
    {
        $tenantIds = $this->tenants->selectIdList($this->conn);
        if ($tenantIds === []) {
            return null;
        }
        $results = [];
        foreach ($tenantIds as $tenantId) {
            try {
                $results[$tenantId] = '用户数量：' . $this->users->countAll($this->conn, TenantScope::of($tenantId));
            } catch (JobTerminatedException $e) {
                // 终止不是单个租户的失败：不再处理后续租户，由执行器按失败记日志
                throw $e;
            } catch (\Throwable $e) {
                $this->logger->error('[execute][租户(' . $tenantId . ') 执行 Job 发生异常', ['exception' => $e]);
                $results[$tenantId] = RootCauseMessage::of($e);
            }
        }

        return self::toJson($results);
    }

    /**
     * JsonUtils.toJsonString(ConcurrentHashMap<Long, String>)：键写成字符串，顺序同 ConcurrentHashMapOrder。
     *
     * @param array<int, string> $results 键按放入的先后
     */
    public static function toJson(array $results): string
    {
        $parts = [];
        foreach (ConcurrentHashMapOrder::of(array_keys($results)) as $tenantId) {
            $parts[] = Json::encode((string) $tenantId) . ':' . Json::encode($results[$tenantId]);
        }

        return '{' . implode(',', $parts) . '}';
    }
}
