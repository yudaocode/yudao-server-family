<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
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
        return $this->rows($this->query($conn)->whereRaw('FIND_IN_SET(?, websites) > 0', [$website])->order('id'));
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
