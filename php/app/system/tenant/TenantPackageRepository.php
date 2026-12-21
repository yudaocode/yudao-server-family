<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_tenant_package 是 Java @TenantIgnore 的 TenantPackageDO，没有 tenant_id 列。
 */
final class TenantPackageRepository
{
    private const string TABLE = 'system_tenant_package';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    /**
     * lock 为 `Db::sharedLock($conn)` 或 true（FOR UPDATE）时在调用方事务里加锁读取。
     */
    public function selectById(ConnectionInterface $conn, int $id, bool|string $lock = false): ?TenantPackageDO
    {
        $query = $this->query($conn)->where('id', '=', $id)->order('id')->limit(1);
        if ($lock !== false) {
            $query = $query->lock($lock);
        }

        return $this->rows($query)[0] ?? null;
    }

    /**
     * 在调用方事务里按编号升序对未删除的套餐行加排他锁（FOR UPDATE），不存在的编号忽略；空集合不查。
     *
     * @param list<int> $ids
     */
    public function lockByIds(ConnectionInterface $conn, array $ids): void
    {
        if ($ids !== []) {
            $this->query($conn)->whereIn('id', array_values(array_unique($ids)))->order('id')->lock(true)->select();
        }
    }

    /**
     * TenantPackageMapper#selectByName（selectOne）：最多取两行，由 Service 判断多行。
     *
     * @return list<TenantPackageDO>
     */
    public function selectByName(ConnectionInterface $conn, string $name): array
    {
        return $this->rows($this->query($conn)->where('name', '=', $name)->order('id')->limit(2));
    }

    /**
     * @return list<TenantPackageDO>
     */
    public function selectListByStatus(ConnectionInterface $conn, int $status): array
    {
        return $this->rows($this->query($conn)->where('status', '=', $status)->order('id'));
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * @param array<string, mixed> $values
     */
    public function update(ConnectionInterface $conn, int $id, array $values, ?int $operator): void
    {
        Db::updateRow($this->query($conn)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * deleteById / deleteByIds：逻辑删除并补 update_time、updater。
     *
     * @param list<int> $ids
     */
    public function deleteByIds(ConnectionInterface $conn, array $ids, ?int $operator): void
    {
        if ($ids !== []) {
            Db::markDeletedBy(Db::table($conn, self::TABLE)->whereIn('id', $ids), self::TABLE, $operator, $this->config->now());
        }
    }

    /**
     * TenantPackageMapper#selectPage：按编号倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<TenantPackageDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, ?string $name, ?int $status, ?string $remark, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $name, $status, $remark, $createTime): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn), 'name', $name);
            $query = Db::eqIfPresent($query, 'status', $status);
            $query = Db::likeIfPresent($query, 'remark', $remark);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_values(array_map(static fn(array $row): TenantPackageDO => TenantPackageDO::fromRow($row, $zone), $rows))];
    }

    /**
     * @return list<TenantPackageDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(
            static fn(array $row): TenantPackageDO => TenantPackageDO::fromRow($row, $zone),
            $query->select()->toArray(),
        ));
    }
}
