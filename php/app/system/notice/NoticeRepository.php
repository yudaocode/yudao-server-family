<?php

declare(strict_types=1);

namespace app\system\notice;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_notice 继承 BaseDO（没有 @TenantIgnore），按租户隔离（NoticeMapper）。
 */
final class NoticeRepository
{
    public const string TABLE = 'system_notice';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn, TenantScope $tenant): BaseQuery
    {
        return Db::notDeleted($tenant->table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, TenantScope $tenant, int $id): ?NoticeDO
    {
        $row = $this->query($conn, $tenant)->where('id', '=', $id)->limit(1)->find();

        return $row === null ? null : NoticeDO::fromRow($row, $this->config->zone());
    }

    /**
     * NoticeMapper#selectPage：title 模糊，status 精确，按 id 倒序。
     *
     * @return array{0: int, 1: list<NoticeDO>}
     */
    public function selectPage(ConnectionInterface $conn, TenantScope $tenant, PageParam $page, ?string $title, ?int $status): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $tenant, $title, $status): BaseQuery {
            return Db::eqIfPresent(Db::likeIfPresent($this->query($conn, $tenant), 'title', $title), 'status', $status);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): NoticeDO => NoticeDO::fromRow($row, $zone), $rows)];
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, TenantScope $tenant, array $row, ?int $operator): int
    {
        $row['tenant_id'] = $tenant->insertId();

        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * @param array<string, mixed> $values
     */
    public function updateById(ConnectionInterface $conn, TenantScope $tenant, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->query($conn, $tenant)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * @param list<int> $ids
     */
    public function deleteByIds(ConnectionInterface $conn, TenantScope $tenant, array $ids, ?int $operator): int
    {
        if ($ids === []) {
            return 0;
        }

        return Db::markDeletedBy($this->query($conn, $tenant)->whereIn('id', $ids), self::TABLE, $operator, $this->config->now());
    }
}
