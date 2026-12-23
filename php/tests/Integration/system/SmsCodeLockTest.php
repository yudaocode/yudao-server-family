<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\db\NamedLock;
use app\system\sms\SmsCodeRepository;
use tests\Integration\IntegrationTestCase;

/**
 * 短信签发的手机号命名锁（SmsCodeRepository#tryLockMobile）：两个连接互斥、释放后可再取、连接关闭即释放、锁名按库区分。
 * MySQL 与 PostgreSQL（advisory 锁）都运行。
 * 慢数据库下超过原先 10 秒租期的签发由 E2E `e2e/php/test_php_sms_lease.py` 经真实 FPM 验证。
 */
final class SmsCodeLockTest extends IntegrationTestCase
{
    public function testLockIsExclusiveAcrossConnectionsUntilReleased(): void
    {
        $repository = self::make(SmsCodeRepository::class);
        $mobile = '139' . substr((string) random_int(100000000, 999999999), 0, 8);
        $a = self::newConnection();
        $b = self::newConnection();

        self::assertTrue($repository->tryLockMobile($a, $mobile));
        self::assertFalse($repository->tryLockMobile($b, $mobile));
        self::assertTrue($repository->tryLockMobile($b, $mobile . '0'), '其它手机号不受影响');
        $repository->unlockMobile($b, $mobile . '0');

        $repository->unlockMobile($a, $mobile);
        self::assertTrue($repository->tryLockMobile($b, $mobile));
        self::assertFalse($repository->tryLockMobile($a, $mobile));
        $repository->unlockMobile($b, $mobile);
    }

    /**
     * lockMobileRow 只在 OceanBase 上使用，这里直接调用，普通 MySQL 也能验证 SQL 与锁的持有范围。
     */
    public function testRowLockIsHeldUntilTransactionEndsAndLeavesNoRow(): void
    {
        self::onlyMySql('行锁只用于 MySQL 协议的 OceanBase');
        $repository = self::make(SmsCodeRepository::class);
        $mobile = '136' . substr((string) random_int(100000000, 999999999), 0, 8);
        $holder = self::newConnection();
        $waiter = self::newConnection();
        // 等锁最多 1 秒；OceanBase 用自己的变量，单位微秒
        $waiter->execute($repository->needsMobileRowLock($waiter) ? 'SET SESSION ob_trx_lock_timeout = 1000000' : 'SET SESSION innodb_lock_wait_timeout = 1');
        try {
            $holder->startTrans();
            $repository->lockMobileRow($holder, $mobile);
            $waiter->startTrans();
            $error = '取得了行锁';
            try {
                $repository->lockMobileRow($waiter, $mobile);
            } catch (\Exception $e) {
                $error = $e->getMessage();
            }
            self::assertStringContainsStringIgnoringCase('lock wait timeout', $error, '持锁事务结束前，同一手机号的另一个事务应等到超时');
            $waiter->rollback();
            $holder->commit();
            $waiter->startTrans();
            $repository->lockMobileRow($waiter, $mobile);
            $waiter->commit();
            self::assertSame([], $waiter->query('SELECT id FROM ' . SmsCodeRepository::TABLE . ' WHERE id < 0'), '占用主键的行不应留下');
        } finally {
            $holder->close();
            $waiter->close();
        }
    }

    public function testLockIsReleasedWhenConnectionCloses(): void
    {
        $repository = self::make(SmsCodeRepository::class);
        $mobile = '138' . substr((string) random_int(100000000, 999999999), 0, 8);
        $a = self::newConnection();
        $b = self::newConnection();

        self::assertTrue($repository->tryLockMobile($a, $mobile));
        $a->close();
        $deadline = microtime(true) + 5;
        do {
            $locked = $repository->tryLockMobile($b, $mobile);
            if (!$locked) {
                usleep(50_000);
            }
        } while (!$locked && microtime(true) < $deadline);
        self::assertTrue($locked, '持有者的连接关闭后锁应释放');
        $repository->unlockMobile($b, $mobile);
    }

    public function testLockNameIsScopedByDatabase(): void
    {
        $repository = self::make(SmsCodeRepository::class);
        $mobile = '137' . substr((string) random_int(100000000, 999999999), 0, 8);
        $a = self::newConnection();
        self::assertTrue($repository->tryLockMobile($a, $mobile));
        if (self::isPostgres()) {
            $expression = str_replace('current_database()', 'CAST(? AS VARCHAR)', NamedLock::postgresKey($a));
            $key = static fn(string $database): int => (int) $a->query(
                'SELECT ' . $expression . ' AS k',
                ['yudao:sms_code_send:', $database, $mobile],
            )[0]['k'];
            $current = $a->query('SELECT current_database() AS db')[0]['db'];
            self::assertIsString($current);
            $held = static fn(int $k): int => (int) $a->query(
                "SELECT COUNT(*) AS c FROM pg_locks WHERE locktype = 'advisory' AND granted AND objsubid = 1 "
                . 'AND CAST(classid AS BIGINT) = ((CAST(? AS BIGINT) >> 32) & 4294967295) AND CAST(objid AS BIGINT) = (CAST(? AS BIGINT) & 4294967295)',
                [$k, $k],
            )[0]['c'];
            self::assertSame(1, $held($key($current)));
            self::assertSame(0, $held($key($current . '_other')));
        } elseif (self::isSqlServer()) {
            // 应用锁本身按库隔离，namedLockHeld 只查当前库
            self::assertTrue(self::namedLockHeld('yudao:sms_code_send:', $mobile));
        } else {
            $used = static fn(string $database): mixed => $a->query(
                "SELECT IS_USED_LOCK(CONCAT('yudao:sms_code_send:', SHA1(CONCAT(?, ':', ?)))) IS NOT NULL AS used",
                [$database, $mobile],
            )[0]['used'];
            $current = $a->query('SELECT DATABASE() AS db')[0]['db'];
            self::assertIsString($current);
            self::assertSame(1, $used($current));
            self::assertSame(0, $used($current . '_other'));
        }
        $repository->unlockMobile($a, $mobile);
    }
}
