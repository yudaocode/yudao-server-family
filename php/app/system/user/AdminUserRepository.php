<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\config\YudaoConfig;
use app\framework\datapermission\DataPermissionScope;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_users 带 tenant_id，并受部门数据权限约束（dept_id、id 列）。登录、令牌签发用到的查询在没有登录用户的上下文里
 * 执行（Java 数据权限规则不生效），这里只按租户过滤；管理接口用带 DataPermissionScope 的方法（查询、计数、更新、删除都
 * 加数据权限条件，同 Java DataPermissionInterceptor）。
 */
final class AdminUserRepository
{
    public const string TABLE = 'system_users';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn, TenantScope $scope): BaseQuery
    {
        return Db::notDeleted($scope->table($conn, self::TABLE), self::TABLE);
    }

    private function scoped(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data): BaseQuery
    {
        return $data->users($this->query($conn, $scope), self::TABLE);
    }

    /**
     * AdminUserMapper#selectByUsername（selectOne）：最多取两行，由 Service 判断多行。
     *
     * @return list<AdminUserDO>
     */
    public function selectByUsername(ConnectionInterface $conn, TenantScope $scope, string $username): array
    {
        return $this->rows($this->query($conn, $scope)->where('username', '=', $username)->order('id')->limit(2));
    }

    /**
     * AdminUserMapper#selectByMobile（selectOne）：最多取两行，由 Service 判断多行。
     *
     * @return list<AdminUserDO>
     */
    public function selectByMobile(ConnectionInterface $conn, TenantScope $scope, string $mobile): array
    {
        return $this->rows($this->query($conn, $scope)->where('mobile', '=', $mobile)->order('id')->limit(2));
    }

    public function selectById(ConnectionInterface $conn, TenantScope $scope, int $id): ?AdminUserDO
    {
        return $this->rows($this->query($conn, $scope)->where('id', '=', $id)->limit(1))[0] ?? null;
    }

    /**
     * 签发令牌前在调用方事务里对用户行加共享锁（FOR SHARE），与禁用、删除用户的写锁串行。
     */
    public function lockForToken(ConnectionInterface $conn, TenantScope $scope, int $id): ?AdminUserDO
    {
        return $this->rows($this->query($conn, $scope)->where('id', '=', $id)->limit(1)->lock('FOR SHARE'))[0] ?? null;
    }

    /**
     * 在调用方事务里对用户行加排他锁（FOR UPDATE），绑定社交用户时与停用、删除用户串行。
     */
    public function lockForUpdate(ConnectionInterface $conn, TenantScope $scope, int $id): ?AdminUserDO
    {
        return $this->rows($this->query($conn, $scope)->where('id', '=', $id)->limit(1)->lock(true))[0] ?? null;
    }

    /**
     * AdminUserServiceImpl#updateUserLogin：写 login_ip、login_date、update_time；请求带有效登录令牌时还写 updater。
     */
    public function updateLogin(ConnectionInterface $conn, TenantScope $scope, int $id, string $ip, ?int $operator, \DateTimeImmutable $now): void
    {
        $values = ['login_ip' => $ip, 'login_date' => Db::formatTime($now), 'update_time' => Db::formatTime($now)];
        if ($operator !== null) {
            $values['updater'] = (string) $operator;
        }
        $this->query($conn, $scope)->where('id', '=', $id)->update($values);
    }

    // ---------- 管理接口（租户 + 部门数据权限） ----------

    public function selectScopedById(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, int $id): ?AdminUserDO
    {
        return $this->rows($this->scoped($conn, $scope, $data)->where(self::TABLE . '.id', '=', $id)->order('id')->limit(1))[0] ?? null;
    }

    /**
     * 按唯一列（username、mobile、email）取主键最小的一行（selectOne，同 Go）。
     */
    public function selectScopedByColumn(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, string $column, string $value): ?AdminUserDO
    {
        return $this->rows($this->scoped($conn, $scope, $data)->where(self::TABLE . '.' . $column, '=', $value)->order('id')->limit(1))[0] ?? null;
    }

    /**
     * 在调用方事务里对范围内的用户行加排他锁，返回是否匹配到行（对应 Java updateById 的 matched rows；PDO MySQL 默认
     * 返回 changed rows，幂等的禁用不会计数）。锁序：用户行先于刷新令牌行、访问令牌行。
     */
    public function lockScoped(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, int $id): bool
    {
        return $this->scoped($conn, $scope, $data)->where(self::TABLE . '.id', '=', $id)->limit(1)->lock(true)->column('id') !== [];
    }

    /**
     * AdminUserMapper#selectCount()：租户内受数据权限约束的用户数。
     */
    public function countScoped(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data): int
    {
        return (int) $this->scoped($conn, $scope, $data)->count();
    }

    /**
     * 租户内未删除的用户数，不套数据权限（DemoJob 的 adminUserMapper.selectList().size()：调度线程没有登录用户）。
     */
    public function countAll(ConnectionInterface $conn, TenantScope $scope): int
    {
        return (int) $this->query($conn, $scope)->count();
    }

    /**
     * @param array<string, mixed> $row null 的列不写（取列默认值）
     */
    public function insert(ConnectionInterface $conn, TenantScope $scope, array $row, ?int $operator): int
    {
        $row['tenant_id'] = $scope->insertId();

        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * updateById：只写给出的列，补 update_time、updater；受数据权限约束，范围外的用户不更新。
     *
     * @param array<string, mixed> $values
     */
    public function updateScoped(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->scoped($conn, $scope, $data)->where(self::TABLE . '.id', '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * deleteById：逻辑删除并补 update_time、updater（MyBatis-Plus 3.5.18.1 deleteById 的填充），受数据权限约束，
     * 返回删除的行数。
     */
    public function deleteScoped(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, int $id, ?int $operator): int
    {
        return Db::markDeletedBy($this->scoped($conn, $scope, $data)->where(self::TABLE . '.id', '=', $id), self::TABLE, $operator, $this->config->now());
    }

    /**
     * AdminUserMapper#selectPage：按编号倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @param list<int>|null $deptIds 为 null 时不按部门过滤
     * @param list<int>|null $userIds 为 null 时不按用户过滤
     * @return array{0: int, 1: list<AdminUserDO>}
     */
    public function selectPage(
        ConnectionInterface $conn,
        TenantScope $scope,
        DataPermissionScope $data,
        PageParam $page,
        ?string $username,
        ?string $mobile,
        ?int $status,
        array $createTime,
        ?array $deptIds,
        ?array $userIds,
    ): array {
        [$total, $rows] = $page->paginate(function () use ($conn, $scope, $data, $username, $mobile, $status, $createTime, $deptIds, $userIds): BaseQuery {
            $query = Db::likeIfPresent($this->scoped($conn, $scope, $data), 'username', $username);
            $query = Db::likeIfPresent($query, 'mobile', $mobile);
            $query = Db::eqIfPresent($query, 'status', $status);
            $query = Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
            if ($deptIds !== null && $deptIds !== []) {
                $query = $query->whereIn('dept_id', $deptIds);
            }
            if ($userIds !== null && $userIds !== []) {
                $query = $query->whereIn(self::TABLE . '.id', $userIds);
            }

            return $query;
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_values(array_map(static fn(array $row): AdminUserDO => AdminUserDO::fromRow($row, $zone), $rows))];
    }

    /**
     * selectByIds：按主键升序。
     *
     * @param list<int> $ids
     * @return list<AdminUserDO>
     */
    public function selectScopedByIds(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, array $ids): array
    {
        if ($ids === []) {
            return [];
        }

        return $this->rows($this->scoped($conn, $scope, $data)->whereIn(self::TABLE . '.id', $ids)->order('id'));
    }

    /**
     * AdminUserMapper#selectListByStatus（可再按部门过滤）。
     *
     * @return list<AdminUserDO>
     */
    public function selectScopedListByStatus(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, int $status, ?int $deptId): array
    {
        $query = Db::eqIfPresent($this->scoped($conn, $scope, $data)->where('status', '=', $status), 'dept_id', $deptId);

        return $this->rows($query->order('id'));
    }

    /**
     * AdminUserMapper#selectListByNickname：`nickname LIKE '%值%'`（值原样匹配，不转义 % 与 _）。
     *
     * @return list<AdminUserDO>
     */
    public function selectScopedListByNickname(ConnectionInterface $conn, TenantScope $scope, DataPermissionScope $data, string $nickname): array
    {
        return $this->rows($this->scoped($conn, $scope, $data)->whereLike('nickname', '%' . $nickname . '%')->order('id'));
    }

    /**
     * @return list<AdminUserDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(
            static fn(array $row): AdminUserDO => AdminUserDO::fromRow($row, $zone),
            $query->select()->toArray(),
        ));
    }
}
