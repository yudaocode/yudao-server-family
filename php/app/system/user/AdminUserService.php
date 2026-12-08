<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\config\YudaoConfig;
use app\framework\tenant\TenantScope;
use think\db\ConnectionInterface;

/**
 * 管理员用户（Java AdminUserServiceImpl 中登录用到的部分）。
 */
final class AdminUserService
{
    /** system_users.login_ip 的列宽。 */
    private const int LOGIN_IP_WIDTH = 50;

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly AdminUserRepository $repository,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * AdminUserServiceImpl#getUserByUsername：多于一行未删除的同名用户时按系统异常（MyBatis-Plus TooManyResultsException）。
     */
    public function getUserByUsername(TenantScope $scope, string $username): ?AdminUserDO
    {
        $rows = $this->repository->selectByUsername($this->conn, $scope, $username);
        if (count($rows) > 1) {
            throw new \RuntimeException('租户 ' . $scope . ' 下有多个未删除的同名用户');
        }

        return $rows[0] ?? null;
    }

    /**
     * AdminUserServiceImpl#getUserByMobile（selectByMobile 为 selectOne）：多于一行未删除的同手机号用户时按系统异常；$conn
     * 为 null 时用本请求的连接（事务里传事务所在的连接）。
     */
    public function getUserByMobile(TenantScope $scope, string $mobile, ?ConnectionInterface $conn = null): ?AdminUserDO
    {
        $rows = $this->repository->selectByMobile($conn ?? $this->conn, $scope, $mobile);
        if (count($rows) > 1) {
            throw new \RuntimeException('租户 ' . $scope . ' 下有多个未删除的同手机号用户');
        }

        return $rows[0] ?? null;
    }

    /**
     * AdminUserServiceImpl#getUser；$conn 为 null 时用本请求的连接（事务里传事务所在的连接）。
     */
    public function getUser(TenantScope $scope, int $id, ?ConnectionInterface $conn = null): ?AdminUserDO
    {
        return $this->repository->selectById($conn ?? $this->conn, $scope, $id);
    }

    /**
     * 在调用方事务里锁住用户行，返回未删除的用户。
     */
    public function lockForToken(ConnectionInterface $conn, TenantScope $scope, int $id): ?AdminUserDO
    {
        return $this->repository->lockForToken($conn, $scope, $id);
    }

    /**
     * AdminUserServiceImpl#updateUserLogin。login_ip 按列宽 50 个字符截断（Java 在 MySQL 严格模式下写库失败）。
     */
    public function updateUserLogin(TenantScope $scope, int $id, string $ip, ?int $operator): void
    {
        $ip = mb_substr($ip, 0, self::LOGIN_IP_WIDTH);
        $this->repository->updateLogin($this->conn, $scope, $id, $ip, $operator, $this->config->now());
    }

    /**
     * BCryptPasswordEncoder#encode（强度 10）。PHP 生成 `$2y$` 前缀，与 `$2a$` 是同一算法，按 Spring 默认版本写成 `$2a$`。
     */
    public static function encodePassword(string $raw): string
    {
        return '$2a$' . substr(password_hash($raw, PASSWORD_BCRYPT, ['cost' => 10]), 4);
    }

    /**
     * Spring BCryptPasswordEncoder#matches：哈希为空或格式不合法时返回 false。`$2a$`、`$2y$`、`$2b$` 都能校验。
     */
    public function isPasswordMatch(string $raw, string $encoded): bool
    {
        if ($encoded === '' || preg_match('/^\$2[aby]?\$\d\d\$[.\/A-Za-z0-9]{53}$/', $encoded) !== 1) {
            return false;
        }

        return password_verify($raw, $encoded);
    }
}
