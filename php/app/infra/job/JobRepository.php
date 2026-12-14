<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * infra_job 的查询与写入（JobMapper）。JobDO 是 @TenantIgnore 的实体（没有 tenant_id 列），不按租户过滤。
 */
final class JobRepository
{
    public const string TABLE = 'infra_job';

    /** 处理器名锁的锁名表达式（参数：处理器名）与等待秒数，见 lockHandlerName。 */
    private const string HANDLER_LOCK_NAME = "CONCAT('yudao:job_handler:', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', ?)))";
    private const int HANDLER_LOCK_WAIT_SECONDS = 10;

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    /**
     * 同一处理器名的命名锁（MySQL GET_LOCK，最多等 HANDLER_LOCK_WAIT_SECONDS 秒）：会话级，与事务无关，持有到
     * unlockHandlerName 或连接关闭为止。Java 靠 Quartz 的 JobKey（即处理器名）保证同名只有一个调度，并发的两个创建都通过
     * 查重时后到的在加入 Quartz 时失败并回滚；这里没有 Quartz，用它把「查重 → 写库」在所有进程、实例间串行化，
     * 后到的读到先到的已提交行、报 1_001_001_001。锁名取「库名:处理器名」的 SHA-1，同一服务器上的多个库互不影响。
     * 等不到时按系统异常。
     */
    public function lockHandlerName(ConnectionInterface $conn, string $handlerName): void
    {
        $rows = self::pdo($conn)->query('SELECT GET_LOCK(' . self::HANDLER_LOCK_NAME . ', ' . self::HANDLER_LOCK_WAIT_SECONDS . ') AS locked', [$handlerName]);
        $locked = $rows[0]['locked'] ?? null;
        if ($locked === null || (int) $locked !== 1) {
            throw new \RuntimeException($locked === null ? '获取定时任务处理器名锁失败' : '等待定时任务处理器名锁超时');
        }
    }

    /**
     * 释放 lockHandlerName 取得的锁。RELEASE_LOCK 不是 1（0：锁被别的连接持有；NULL：本连接已不持有）时抛出，查询失败照常抛出。
     */
    public function unlockHandlerName(ConnectionInterface $conn, string $handlerName): void
    {
        $rows = self::pdo($conn)->query('SELECT RELEASE_LOCK(' . self::HANDLER_LOCK_NAME . ') AS released', [$handlerName]);
        $released = $rows[0]['released'] ?? null;
        if ($released === null || (int) $released !== 1) {
            throw new \RuntimeException('释放定时任务处理器名锁失败（RELEASE_LOCK 返回 ' . ($released === null ? 'NULL' : (string) $released) . '）');
        }
    }

    private static function pdo(ConnectionInterface $conn): PDOConnection
    {
        if (!$conn instanceof PDOConnection) {
            throw new \LogicException('定时任务处理器名锁需要 PDO 连接');
        }

        return $conn;
    }

    public function selectById(ConnectionInterface $conn, int $id): ?JobDO
    {
        $row = $this->query($conn)->where('id', '=', $id)->order('id')->limit(1)->find();

        return $row === null ? null : JobDO::fromRow($row, $this->config->zone());
    }

    /**
     * 同处理器名的第一行（按主键升序）；excludeId 不为 null 时排除该任务。查重取第一行（同 Go；Java selectOne 在库里
     * 已有多行同名时按系统异常）。
     */
    public function selectFirstByHandlerName(ConnectionInterface $conn, string $handlerName, ?int $excludeId = null): ?JobDO
    {
        $query = $this->query($conn)->where('handler_name', '=', $handlerName);
        if ($excludeId !== null) {
            $query = $query->where('id', '<>', $excludeId);
        }
        $row = $query->order('id')->limit(1)->find();

        return $row === null ? null : JobDO::fromRow($row, $this->config->zone());
    }

    /**
     * @param list<int> $ids
     * @return list<JobDO>
     */
    public function selectByIds(ConnectionInterface $conn, array $ids): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(
            static fn(array $row): JobDO => JobDO::fromRow($row, $zone),
            $this->query($conn)->whereIn('id', $ids)->order('id')->select()->toArray(),
        ));
    }

    /**
     * 全部未删除的任务，按 id 升序（调度进程对账用，JobMapper#selectList）。
     *
     * @return list<JobDO>
     */
    public function selectAll(ConnectionInterface $conn): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(
            static fn(array $row): JobDO => JobDO::fromRow($row, $zone),
            $this->query($conn)->order('id')->select()->toArray(),
        ));
    }

    /**
     * JobMapper#selectPage：name、handler_name 模糊，status 精确，按 id 倒序。
     *
     * @return array{0: int, 1: list<JobDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, ?string $name, ?int $status, ?string $handlerName): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $name, $status, $handlerName): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn), 'name', $name);
            $query = Db::eqIfPresent($query, 'status', $status);

            return Db::likeIfPresent($query, 'handler_name', $handlerName);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): JobDO => JobDO::fromRow($row, $zone), $rows)];
    }

    /**
     * 写入一行，请求里带 id 时照写（BeanUtils 同名映射），显式编号与自增的返回规则见 Db::insertRow。
     *
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * @param array<string, mixed> $values
     */
    public function updateById(ConnectionInterface $conn, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->query($conn)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * @param list<int> $ids
     */
    public function deleteByIds(ConnectionInterface $conn, array $ids, ?int $operator): int
    {
        if ($ids === []) {
            return 0;
        }

        return Db::markDeletedBy($this->query($conn)->whereIn('id', $ids), self::TABLE, $operator, $this->config->now());
    }
}
