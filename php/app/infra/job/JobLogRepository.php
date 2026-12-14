<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * infra_job_log 的查询与写入（JobLogMapper）。JobLogDO 是 @TenantIgnore 的实体（没有 tenant_id 列）。
 */
final class JobLogRepository
{
    public const string TABLE = 'infra_job_log';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, int $id): ?JobLogDO
    {
        $row = $this->query($conn)->where('id', '=', $id)->order('id')->limit(1)->find();

        return $row === null ? null : JobLogDO::fromRow($row, $this->config->zone());
    }

    /**
     * JobLogMapper#selectPage：job_id、status 精确，handler_name 模糊，begin_time 不早于 beginTime、end_time 不晚于
     * endTime，按 id 倒序。
     *
     * @return array{0: int, 1: list<JobLogDO>}
     */
    public function selectPage(
        ConnectionInterface $conn,
        PageParam $page,
        ?int $jobId,
        ?string $handlerName,
        ?\DateTimeImmutable $beginTime,
        ?\DateTimeImmutable $endTime,
        ?int $status,
    ): array {
        [$total, $rows] = $page->paginate(function () use ($conn, $jobId, $handlerName, $beginTime, $endTime, $status): BaseQuery {
            $query = Db::eqIfPresent($this->query($conn), 'job_id', $jobId);
            $query = Db::likeIfPresent($query, 'handler_name', $handlerName);
            if ($beginTime !== null) {
                $query = $query->where('begin_time', '>=', Db::formatTime($beginTime));
            }
            if ($endTime !== null) {
                $query = $query->where('end_time', '<=', Db::formatTime($endTime));
            }

            return Db::eqIfPresent($query, 'status', $status);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): JobLogDO => JobLogDO::fromRow($row, $zone), $rows)];
    }

    /**
     * 写入一行执行日志。调度与执行进程没有登录用户，creator、updater 取列默认值。
     *
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, array $row): int
    {
        return Db::insertRow($conn, self::TABLE, $row, null, $this->config->now());
    }

    /**
     * @param array<string, mixed> $values
     */
    public function updateById(ConnectionInterface $conn, int $id, array $values): int
    {
        return Db::updateRow($this->query($conn)->where('id', '=', $id), $values, null, $this->config->now());
    }

    /**
     * JobLogMapper#deleteByCreateTimeLt 的批量循环，见 Db::cleanBefore。
     */
    public function cleanBefore(ConnectionInterface $conn, int $exceedDay, int $deleteLimit): int
    {
        return Db::cleanBefore($conn, self::TABLE, 'create_time', $this->config->now(), $exceedDay, $deleteLimit);
    }
}
