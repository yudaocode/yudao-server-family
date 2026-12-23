<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\db\enums\DbType;
use app\framework\db\NamedLock;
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
    public const string HANDLER_LOCK_PREFIX = 'yudao:job_handler:';
    private const int HANDLER_LOCK_WAIT_SECONDS = 10;

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    /**
     * OceanBase 4.4 首次并发 GET_LOCK 同一名字时可能各分配一个锁编号，两个会话都返回成功，改用 lockHandlerRow。
     */
    public function usesHandlerRowLock(PDOConnection $conn): bool
    {
        return $conn->getConfig('type') === DbType::MY_SQL
            && str_contains((string) $conn->query('SELECT VERSION() AS version')[0]['version'], 'OceanBase');
    }

    /**
     * 在当前事务里占用由处理器名算出的负数主键：插入后马上删除，行锁保留到事务结束，提交后不留行，空表同样适用。
     * 同名的另一个事务在插入时等待，超过数据库的锁等待时间按系统异常。查重另发语句，在 READ COMMITTED 下读取前一事务
     * 已提交的结果。不同名字算出同一主键时只会多等。
     */
    public function lockHandlerRow(PDOConnection $conn, string $handlerName): void
    {
        $id = -(int) hexdec(substr(sha1($handlerName), 0, 13)) - 1;
        $conn->execute('INSERT INTO ' . self::TABLE . " (id, name, status, handler_name, cron_expression) VALUES (?, '', 0, '', '')", [$id]);
        $conn->execute('DELETE FROM ' . self::TABLE . ' WHERE id = ?', [$id]);
    }

    /**
     * 同一处理器名的命名锁（NamedLock，最多等 HANDLER_LOCK_WAIT_SECONDS 秒）：会话级，与事务无关，持有到
     * unlockHandlerName 或连接关闭为止。Java 靠 Quartz 的 JobKey（即处理器名）保证同名只有一个调度，并发的两个创建都通过
     * 查重时后到的在加入 Quartz 时失败并回滚；这里没有 Quartz，用它把「查重 → 写库」在所有进程、实例间串行化，
     * 后到的读到先到的已提交行、报 1_001_001_001。键取「库名:处理器名」，同一服务器上的多个库互不影响。
     * 等不到时按系统异常。
     */
    public function lockHandlerName(ConnectionInterface $conn, string $handlerName): void
    {
        $locked = NamedLock::get($conn, self::HANDLER_LOCK_PREFIX, $handlerName, self::HANDLER_LOCK_WAIT_SECONDS);
        if ($locked !== 1) {
            throw new \RuntimeException($locked === null ? '获取定时任务处理器名锁失败' : '等待定时任务处理器名锁超时');
        }
    }

    /**
     * 释放 lockHandlerName 取得的锁。返回值（NamedLock::release，同 RELEASE_LOCK）不是 1（0：锁被别的连接持有；NULL：本连接
     * 已不持有）时抛出，查询失败照常抛出。
     */
    public function unlockHandlerName(ConnectionInterface $conn, string $handlerName): void
    {
        $released = NamedLock::release($conn, self::HANDLER_LOCK_PREFIX, $handlerName);
        if ($released !== 1) {
            throw new \RuntimeException('释放定时任务处理器名锁失败（RELEASE_LOCK 返回 ' . ($released === null ? 'NULL' : (string) $released) . '）');
        }
    }

    public function selectById(ConnectionInterface $conn, int $id): ?JobDO
    {
        $row = $this->query($conn)->where('id', '=', $id)->order('id')->limit(1)->find();

        return $row === null ? null : JobDO::fromRow($row, $this->config->zone());
    }

    /**
     * JobMapper#selectByHandlerName（selectOne）。
     */
    public function selectByHandlerName(ConnectionInterface $conn, string $handlerName): ?JobDO
    {
        $row = Db::one($this->query($conn)->where('handler_name', '=', $handlerName)->limit(2)->select()->toArray());

        return $row === null ? null : JobDO::fromRow($row, $this->config->zone());
    }

    /** 除 id 之外是否还有任务用这个处理器名。 */
    public function existsOtherHandlerName(ConnectionInterface $conn, string $handlerName, int $id): bool
    {
        return $this->query($conn)->where('handler_name', '=', $handlerName)->where('id', '<>', $id)->limit(1)->column('id') !== [];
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
