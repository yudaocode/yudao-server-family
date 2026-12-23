<?php

declare(strict_types=1);

namespace app\framework\db;

use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * 会话级的数据库命名锁：持有到 release 或连接关闭为止，与事务无关，没有租期；可重入，取几次要放几次。
 *
 * - MySQL：`GET_LOCK` / `RELEASE_LOCK`，锁名 `前缀 + SHA1(库名:键)`（锁名在整个服务器上共享，带库名让同一服务器上的
 *   多个库互不影响；前缀不超过 24 个字符时锁名不超过 64）。
 * - PostgreSQL：会话级 advisory 锁，键为 `hashtextextended(前缀 || 库名 || ':' || 键, 0)`（64 位，理论上可能与别的锁名
 *   撞到同一个键，撞到时只多等）。`pg_advisory_lock` 不能限时，等待改为每 50 毫秒 `pg_try_advisory_lock` 一次直到期限，
 *   不改会话的 lock_timeout，在事务里调用也不会让事务进入出错状态。
 * - SQL Server：所有者为会话的 `sp_getapplock`，锁名 `前缀 + SHA1(键)`，按库隔离。
 *
 * 各库的返回值都按 MySQL 的约定给出，调用方不区分方言。
 */
final class NamedLock
{
    /** MySQL 锁名表达式，绑定 [前缀, 键]。 */
    public const string MYSQL_NAME = "CONCAT(?, SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', ?)))";

    private const int POLL_MICROSECONDS = 50_000;

    /** PostgreSQL advisory 锁的键表达式，绑定 [前缀, 键]。openGauss 5 缺少 hashtextextended，取 MD5 的前 64 位。 */
    public static function postgresKey(ConnectionInterface $conn): string
    {
        $name = "CAST(? AS VARCHAR) || current_database() || ':' || CAST(? AS VARCHAR)";
        $version = (string) self::pdo($conn)->connect()->getAttribute(\PDO::ATTR_SERVER_VERSION);

        return version_compare($version, '11', '<')
            ? "('x' || substr(md5($name), 1, 16))::bit(64)::bigint"
            : "hashtextextended($name, 0)";
    }

    /**
     * 取锁，最多等 waitSeconds 秒（0 为不等）。返回值同 `GET_LOCK`：1 取得，0 超时，null 出错（只有 MySQL 会返回）。
     */
    public static function get(ConnectionInterface $conn, string $prefix, string $key, int $waitSeconds): ?int
    {
        $pdo = self::pdo($conn);
        if (Db::isSqlServer($conn)) {
            // 返回值不小于 0 为取得，-1 为超时，其余是取消、死锁或参数错误
            $result = (int) $pdo->query("SET NOCOUNT ON; DECLARE @result int; EXEC @result = sp_getapplock @Resource = ?, @LockMode = 'Exclusive', "
                . "@LockOwner = 'Session', @LockTimeout = " . $waitSeconds * 1000 . '; SELECT @result AS locked', [$prefix . sha1($key)])[0]['locked'];

            return $result >= 0 ? 1 : ($result === -1 ? 0 : null);
        }
        if (!Db::isPostgres($conn)) {
            $locked = $pdo->query('SELECT GET_LOCK(' . self::MYSQL_NAME . ', ' . $waitSeconds . ') AS locked', [$prefix, $key])[0]['locked'] ?? null;

            return $locked === null ? null : (int) $locked;
        }
        $lockKey = self::postgresKey($pdo);
        $deadline = hrtime(true) + $waitSeconds * 1_000_000_000;
        while (true) {
            $locked = $pdo->query('SELECT pg_try_advisory_lock(' . $lockKey . ') AS locked', [$prefix, $key])[0]['locked'] ?? null;
            if ($locked === true) {
                return 1;
            }
            if (hrtime(true) >= $deadline) {
                return 0;
            }
            usleep(self::POLL_MICROSECONDS);
        }
    }

    /**
     * 放锁。返回值同 `RELEASE_LOCK`：1 已释放，0 锁在别的连接手里，null 没有任何连接持有（本连接已不持有）。
     * PostgreSQL 的 `pg_advisory_unlock` 只报告本会话是否持有，为假时再查 pg_locks 区分 0 与 null。
     */
    public static function release(ConnectionInterface $conn, string $prefix, string $key): ?int
    {
        $pdo = self::pdo($conn);
        if (Db::isSqlServer($conn)) {
            // 本会话没有持有时 sp_releaseapplock 直接报错，先判断；APPLOCK_TEST 为 0 说明锁在别的会话手里
            $released = $pdo->query(<<<'SQL'
                SET NOCOUNT ON;
                DECLARE @name nvarchar(255) = ?, @result int;
                IF APPLOCK_MODE('public', @name, 'Session') = 'NoLock'
                    SET @result = CASE APPLOCK_TEST('public', @name, 'Exclusive', 'Session') WHEN 0 THEN 0 END;
                ELSE
                BEGIN
                    EXEC @result = sp_releaseapplock @Resource = @name, @LockOwner = 'Session';
                    SET @result = CASE @result WHEN 0 THEN 1 END;
                END;
                SELECT @result AS released
                SQL, [$prefix . sha1($key)])[0]['released'] ?? null;

            return $released === null ? null : (int) $released;
        }
        if (!Db::isPostgres($conn)) {
            $released = $pdo->query('SELECT RELEASE_LOCK(' . self::MYSQL_NAME . ') AS released', [$prefix, $key])[0]['released'] ?? null;

            return $released === null ? null : (int) $released;
        }
        $released = $pdo->query(
            'WITH k AS (SELECT ' . self::postgresKey($pdo) . ' AS v) SELECT CASE WHEN pg_advisory_unlock(k.v) THEN 1 '
            . "WHEN EXISTS (SELECT 1 FROM pg_locks l WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1 "
            . 'AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database()) '
            . 'AND CAST(l.classid AS BIGINT) = ((k.v >> 32) & 4294967295) AND CAST(l.objid AS BIGINT) = (k.v & 4294967295)) THEN 0 '
            . 'END AS released FROM k',
            [$prefix, $key],
        )[0]['released'] ?? null;

        return $released === null ? null : (int) $released;
    }

    private static function pdo(ConnectionInterface $conn): PDOConnection
    {
        if (!$conn instanceof PDOConnection) {
            throw new \LogicException('命名锁需要 PDO 连接');
        }

        return $conn;
    }
}
