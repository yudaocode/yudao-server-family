<?php

declare(strict_types=1);

namespace tests\Integration\infra;

use app\framework\db\Db;
use app\infra\job\JobRepository;
use tests\Integration\IntegrationTestCase;
use think\db\PDOConnection;

/**
 * 任务表的主键行锁（JobRepository#lockHandlerRow）在真库上的互斥。服务只在 OceanBase 上用它，这里直接调用，普通 MySQL 也能
 * 验证 SQL 与锁的持有范围；OceanBase 自身的行为仍要在 OceanBase 上运行本用例才算验证。
 */
final class JobHandlerRowLockTest extends IntegrationTestCase
{
    public function testLocksUntilTransactionEndsAndLeavesNoRow(): void
    {
        self::onlyMySql('行锁只用于 MySQL 协议的 OceanBase');
        $repository = self::make(JobRepository::class);
        $name = 'it-row-lock-' . self::suffix();
        $before = $this->negativeIds();
        $holder = self::newConnection();
        $waiter = self::newConnection();
        // 等锁最多 1 秒；OceanBase 用自己的变量，单位微秒
        $waiter->execute($repository->usesHandlerRowLock($waiter) ? 'SET SESSION ob_trx_lock_timeout = 1000000' : 'SET SESSION innodb_lock_wait_timeout = 1');
        try {
            foreach (['commit', 'rollback'] as $finish) {
                $this->begin($holder);
                $repository->lockHandlerRow($holder, $name);

                $this->begin($waiter);
                $repository->lockHandlerRow($waiter, $name . '-其它');
                $error = '取得了行锁';
                try {
                    $repository->lockHandlerRow($waiter, $name);
                } catch (\Exception $e) {
                    $error = $e->getMessage();
                }
                self::assertStringContainsStringIgnoringCase('lock wait timeout', $error, '持锁事务结束前，同名的另一个事务应等到超时');
                $waiter->rollback();

                if ($finish === 'commit') {
                    $holder->commit();
                } else {
                    $holder->rollback();
                }
                $this->begin($waiter);
                $repository->lockHandlerRow($waiter, $name);
                $waiter->commit();
                self::assertSame($before, $this->negativeIds(), '占用主键的行不应留下');
            }
        } finally {
            $holder->close();
            $waiter->close();
        }
    }

    private function begin(PDOConnection $conn): void
    {
        $conn->execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED');
        $conn->startTrans();
    }

    private function negativeIds(): int
    {
        return (int) Db::table(self::conn(), JobRepository::TABLE)->where('id', '<', 0)->count();
    }
}
