<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_social_client（SocialClientMapper），按租户隔离。
 */
final class SocialClientRepository
{
    public const string TABLE = 'system_social_client';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn, TenantScope $tenant): BaseQuery
    {
        return Db::notDeleted($tenant->table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, TenantScope $tenant, int $id): ?SocialClientDO
    {
        return $this->rows($this->query($conn, $tenant)->where('id', '=', $id)->limit(1))[0] ?? null;
    }

    /**
     * 同租户、平台、用户类型的客户端，按编号升序最多取 limit 行（selectOne 由 Service 判断多行）。
     *
     * @return list<SocialClientDO>
     */
    public function selectByType(ConnectionInterface $conn, TenantScope $tenant, int $socialType, int $userType, int $limit): array
    {
        return $this->rows($this->query($conn, $tenant)->where('social_type', '=', $socialType)->where('user_type', '=', $userType)
            ->order('id')->limit($limit));
    }

    /**
     * SocialClientMapper#selectPage：name、clientId 模糊，socialType、userType、status 精确，按 id 倒序。
     *
     * @return array{0: int, 1: list<SocialClientDO>}
     */
    public function selectPage(ConnectionInterface $conn, TenantScope $tenant, PageParam $page, ?string $name, ?int $socialType, ?int $userType, ?string $clientId, ?int $status): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $tenant, $name, $socialType, $userType, $clientId, $status): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn, $tenant), 'name', $name);
            $query = Db::eqIfPresent($query, 'social_type', $socialType);
            $query = Db::eqIfPresent($query, 'user_type', $userType);
            $query = Db::likeIfPresent($query, 'client_id', $clientId);

            return Db::eqIfPresent($query, 'status', $status);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): SocialClientDO => SocialClientDO::fromRow($row, $zone), $rows)];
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

    /**
     * @return list<SocialClientDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): SocialClientDO => SocialClientDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
