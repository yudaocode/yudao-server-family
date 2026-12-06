<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_users 带 tenant_id，并受部门数据权限约束（dept_id、id 列）。登录、令牌签发用到的查询在没有登录用户的上下文里
 * 执行（Java 数据权限规则不生效），这里只按租户过滤；管理接口另用带数据范围的方法。
 */
final class AdminUserRepository
{
    private const string TABLE = 'system_users';

    private function query(ConnectionInterface $conn, TenantScope $scope): BaseQuery
    {
        return Db::notDeleted($scope->table($conn, self::TABLE), self::TABLE);
    }

    /**
     * AdminUserMapper#selectByUsername（selectOne）：最多取两行，由 Service 判断多行。
     *
     * @return list<AdminUserDO>
     */
    public function selectByUsername(ConnectionInterface $conn, TenantScope $scope, string $username): array
    {
        return self::rows($this->query($conn, $scope)->where('username', '=', $username)->order('id')->limit(2));
    }

    public function selectById(ConnectionInterface $conn, TenantScope $scope, int $id): ?AdminUserDO
    {
        return self::rows($this->query($conn, $scope)->where('id', '=', $id)->limit(1))[0] ?? null;
    }

    /**
     * 签发令牌前在调用方事务里对用户行加共享锁（FOR SHARE），与禁用、删除用户的写锁串行。
     */
    public function lockForToken(ConnectionInterface $conn, TenantScope $scope, int $id): ?AdminUserDO
    {
        return self::rows($this->query($conn, $scope)->where('id', '=', $id)->limit(1)->lock('FOR SHARE'))[0] ?? null;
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

    /**
     * @return list<AdminUserDO>
     */
    private static function rows(BaseQuery $query): array
    {
        return array_values(array_map(
            static fn(array $row): AdminUserDO => AdminUserDO::fromRow($row),
            $query->select()->toArray(),
        ));
    }
}
