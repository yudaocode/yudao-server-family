<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_tenant 是 Java @TenantIgnore 的 TenantDO，没有 tenant_id 列，查询不加租户条件。
 */
final class TenantRepository
{
    private const string TABLE = 'system_tenant';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    /**
     * TenantMapper#selectByName（selectOne）：最多取两行，由 Service 判断多行。
     *
     * @return list<TenantDO>
     */
    public function selectByName(ConnectionInterface $conn, string $name): array
    {
        return $this->rows($this->query($conn)->where('name', '=', $name)->order('id')->limit(2));
    }

    public function selectById(ConnectionInterface $conn, int $id): ?TenantDO
    {
        return $this->rows($this->query($conn)->where('id', '=', $id)->limit(1))[0] ?? null;
    }

    /**
     * 租户的账号额度（account_count）；租户不存在时返回 null。
     */
    public function selectAccountCount(ConnectionInterface $conn, int $id): ?int
    {
        $values = $this->query($conn)->where('id', '=', $id)->limit(1)->column('account_count');

        return $values === [] ? null : (int) reset($values);
    }

    /**
     * TenantServiceImpl#getTenantIdList：全部未删除租户的编号（不看状态与过期时间），按编号升序。
     *
     * @return list<int>
     */
    public function selectIdList(ConnectionInterface $conn): array
    {
        return array_map(intval(...), array_values($this->query($conn)->order('id')->column('id')));
    }

    /**
     * @return list<TenantDO>
     */
    public function selectListByStatus(ConnectionInterface $conn, int $status): array
    {
        return $this->rows($this->query($conn)->where('status', '=', $status)->order('id'));
    }

    /**
     * TenantMapper#selectListByWebsite：MyBatisUtils.findInSet("websites") 的 MySQL 形式。
     *
     * @return list<TenantDO>
     */
    public function selectListByWebsite(ConnectionInterface $conn, string $website): array
    {
        return $this->rows(Db::findInSet($this->query($conn), 'websites', $website)->order('id'));
    }

    /**
     * 在调用方事务里对租户行加排他锁读取（当前读）。
     */
    public function lockById(ConnectionInterface $conn, int $id): ?TenantDO
    {
        return $this->rows($this->query($conn)->where('id', '=', $id)->limit(1)->lock(true))[0] ?? null;
    }

    /**
     * @return list<TenantDO>
     */
    public function selectListByPackageId(ConnectionInterface $conn, int $packageId): array
    {
        return $this->rows($this->query($conn)->where('package_id', '=', $packageId)->order('id'));
    }

    public function countByPackageId(ConnectionInterface $conn, int $packageId): int
    {
        return (int) $this->query($conn)->where('package_id', '=', $packageId)->count();
    }

    /**
     * @param array<string, mixed> $row null 的列不写（取列默认值）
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
     * TenantMapper#selectPage：按编号倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<TenantDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, ?string $name, ?string $contactName, ?string $contactMobile, ?int $status, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $name, $contactName, $contactMobile, $status, $createTime): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn), 'name', $name);
            $query = Db::likeIfPresent($query, 'contact_name', $contactName);
            $query = Db::likeIfPresent($query, 'contact_mobile', $contactMobile);
            $query = Db::eqIfPresent($query, 'status', $status);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_values(array_map(static fn(array $row): TenantDO => TenantDO::fromRow($row, $zone), $rows))];
    }

    /**
     * @return list<TenantDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(
            static fn(array $row): TenantDO => TenantDO::fromRow($row, $zone),
            $query->select()->toArray(),
        ));
    }
}
