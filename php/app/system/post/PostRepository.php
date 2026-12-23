<?php

declare(strict_types=1);

namespace app\system\post;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_post、system_user_post 继承 BaseDO（没有 @TenantIgnore），按租户隔离；不受部门数据权限约束
 * （PostMapper、UserPostMapper）。
 */
final class PostRepository
{
    public const string TABLE = 'system_post';
    public const string USER_POST = 'system_user_post';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn, TenantScope $tenant): BaseQuery
    {
        return Db::notDeleted($tenant->table($conn, self::TABLE), self::TABLE);
    }

    private function userPostQuery(ConnectionInterface $conn, TenantScope $tenant): BaseQuery
    {
        return Db::notDeleted($tenant->table($conn, self::USER_POST), self::USER_POST);
    }

    public function selectById(ConnectionInterface $conn, TenantScope $tenant, int $id): ?PostDO
    {
        return $this->first($this->query($conn, $tenant)->where('id', '=', $id));
    }

    public function selectByName(ConnectionInterface $conn, TenantScope $tenant, string $name): ?PostDO
    {
        return $this->first($this->query($conn, $tenant)->where('name', '=', $name));
    }

    public function selectByCode(ConnectionInterface $conn, TenantScope $tenant, string $code): ?PostDO
    {
        return $this->first($this->query($conn, $tenant)->where('code', '=', $code));
    }

    /**
     * @param list<int> $ids
     * @return list<PostDO>
     */
    public function selectByIds(ConnectionInterface $conn, TenantScope $tenant, array $ids): array
    {
        if ($ids === []) {
            return [];
        }

        return $this->rows($this->query($conn, $tenant)->whereIn('id', $ids)->order('id'));
    }

    /**
     * @return list<PostDO>
     */
    public function selectListByStatus(ConnectionInterface $conn, TenantScope $tenant, int $status): array
    {
        return $this->rows($this->query($conn, $tenant)->where('status', '=', $status)->order('id'));
    }

    /**
     * PostMapper#selectPage：code、name 模糊，status 精确，按 id 倒序。
     *
     * @return array{0: int, 1: list<PostDO>}
     */
    public function selectPage(ConnectionInterface $conn, TenantScope $tenant, PageParam $page, ?string $code, ?string $name, ?int $status): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $tenant, $code, $name, $status): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn, $tenant), 'code', $code);
            $query = Db::likeIfPresent($query, 'name', $name);

            return Db::eqIfPresent($query, 'status', $status);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): PostDO => PostDO::fromRow($row, $zone), $rows)];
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
     * UserPostMapper#selectListByUserId 的岗位编号（按主键顺序）。
     *
     * @return list<int>
     */
    public function selectUserPostIds(ConnectionInterface $conn, TenantScope $tenant, int $userId): array
    {
        return array_values(array_map('intval', $this->userPostQuery($conn, $tenant)->where('user_id', '=', $userId)->order('id')->column('post_id')));
    }

    /**
     * UserPostMapper#insertBatch。
     *
     * @param list<int> $postIds
     */
    public function insertUserPosts(ConnectionInterface $conn, TenantScope $tenant, int $userId, array $postIds, ?int $operator): void
    {
        $now = $this->config->now();
        foreach ($postIds as $postId) {
            Db::insertRow($conn, self::USER_POST, ['user_id' => $userId, 'post_id' => $postId, 'tenant_id' => $tenant->insertId()], $operator, $now);
        }
    }

    /**
     * UserPostMapper#deleteByUserIdAndPostId；postIds 为 null 时按 deleteByUserId 删除全部。按条件删除只改 deleted 列
     * （与 Go 相同；按主键删除才补 update_time、updater）。
     *
     * @param list<int>|null $postIds
     */
    public function deleteUserPosts(ConnectionInterface $conn, TenantScope $tenant, int $userId, ?array $postIds): void
    {
        if ($postIds === []) {
            return;
        }
        $query = $this->userPostQuery($conn, $tenant)->where('user_id', '=', $userId);
        if ($postIds !== null) {
            $query = $query->whereIn('post_id', $postIds);
        }
        Db::markDeleted($query, self::USER_POST);
    }

    private function first(BaseQuery $query): ?PostDO
    {
        $row = Db::one($query->limit(2)->select()->toArray());

        return $row === null ? null : PostDO::fromRow($row, $this->config->zone());
    }

    /**
     * @return list<PostDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): PostDO => PostDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
