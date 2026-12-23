<?php

declare(strict_types=1);

namespace tests\Integration\framework;

use app\framework\db\Db;
use app\framework\db\NamedLock;
use app\framework\db\Transactions;
use tests\Integration\IntegrationTestCase;
use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * 方言相关的数据库入口在本轮专用库上的实际行为，MySQL 与 PostgreSQL 都运行：命名锁（GET_LOCK / advisory 锁）的互斥、
 * 限时、可重入、释放返回值与连接关闭释放；FIND_IN_SET；READ COMMITTED 事务（PostgreSQL 在事务里设置）。
 */
final class NamedLockTest extends IntegrationTestCase
{
    private const string PREFIX = 'it:named_lock:';

    public function testExclusiveTimedReentrantAndReleaseCodes(): void
    {
        $key = 'k-' . self::suffix();
        $a = self::newConnection();
        $b = self::newConnection();

        self::assertSame(1, NamedLock::get($a, self::PREFIX, $key, 0));
        self::assertSame(0, NamedLock::get($b, self::PREFIX, $key, 0), '持锁期间另一连接拿不到');
        self::assertSame(1, NamedLock::get($b, self::PREFIX, $key . 'x', 0), '别的键不受影响');
        self::assertSame(1, NamedLock::release($b, self::PREFIX, $key . 'x'));
        $started = hrtime(true);
        self::assertSame(0, NamedLock::get($b, self::PREFIX, $key, 1), '限时等待到期');
        self::assertGreaterThanOrEqual(0.95, (hrtime(true) - $started) / 1e9);
        self::assertTrue(self::namedLockHeld(self::PREFIX, $key));

        // 可重入：同一连接再取一次，要放两次
        self::assertSame(1, NamedLock::get($a, self::PREFIX, $key, 0));
        self::assertSame(1, NamedLock::release($a, self::PREFIX, $key));
        self::assertSame(0, NamedLock::get($b, self::PREFIX, $key, 0), '还剩一层');
        self::assertSame(1, NamedLock::release($a, self::PREFIX, $key));
        self::assertFalse(self::namedLockHeld(self::PREFIX, $key));
        self::assertNull(NamedLock::release($a, self::PREFIX, $key), '没有人持有：NULL');

        // 锁在别的连接手里时放锁返回 0，锁不受影响
        self::assertSame(1, NamedLock::get($b, self::PREFIX, $key, 0));
        self::assertSame(0, NamedLock::release($a, self::PREFIX, $key), '锁在别的连接手里：0');
        self::assertTrue(self::namedLockHeld(self::PREFIX, $key), '放别人的锁不生效');

        // 持有者的连接关闭后锁释放
        $b->close();
        $deadline = microtime(true) + 5;
        do {
            $locked = NamedLock::get($a, self::PREFIX, $key, 0);
            if ($locked !== 1) {
                usleep(50_000);
            }
        } while ($locked !== 1 && microtime(true) < $deadline);
        self::assertSame(1, $locked, '持有者的连接关闭后锁应释放');
        self::assertSame(1, NamedLock::release($a, self::PREFIX, $key));
        $a->close();
    }

    public function testWaitingGetSucceedsWhenHolderReleasesInTime(): void
    {
        $key = 'w-' . self::suffix();
        // 子进程持锁 1 秒后退出（连接随之关闭）；本连接限时 5 秒，应在期限内拿到
        $child = proc_open([PHP_BINARY, '-r', self::childScript()], [1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes, null, [
            'YUDAO_TEST_DATABASE_URL' => (string) getenv('YUDAO_TEST_DATABASE_URL'),
            'IT_LOCK_PREFIX' => self::PREFIX,
            'IT_LOCK_KEY' => $key,
        ]);
        self::assertIsResource($child);
        $ready = fgets($pipes[1]);
        if ($ready !== "locked\n") {
            // 只在失败时读 stderr：读到 EOF 要等子进程退出，而退出会放锁
            self::fail('子进程未取得锁：' . stream_get_contents($pipes[2]));
        }
        self::assertTrue(self::namedLockHeld(self::PREFIX, $key), '子进程报告后仍持锁');
        $waiter = self::newConnection();
        $started = hrtime(true);
        self::assertSame(1, NamedLock::get($waiter, self::PREFIX, $key, 5));
        $waited = (hrtime(true) - $started) / 1e9;
        self::assertGreaterThan(0.5, $waited, '等到子进程放锁');
        self::assertLessThan(4.5, $waited);
        self::assertSame(1, NamedLock::release($waiter, self::PREFIX, $key));
        fclose($pipes[1]);
        fclose($pipes[2]);
        self::assertSame(0, proc_close($child));
        $waiter->close();
    }

    public function testFindInSet(): void
    {
        $conn = self::conn();
        $suffix = self::suffix();
        // system_tenant.creator 为 NOT NULL，不带操作人的 Db::insert 写 NULL，夹具显式写列默认值
        $id = Db::insert($conn, 'system_tenant', [
            'creator' => '', 'name' => 'it-find-' . $suffix, 'contact_name' => 'it', 'status' => 0, 'websites' => "a-$suffix.example,b-$suffix.example",
            'package_id' => 0, 'expire_time' => '2099-01-01 00:00:00', 'account_count' => 1,
        ]);
        $ids = static fn(string $website): array => array_map('intval', Db::findInSet(Db::table($conn, 'system_tenant'), 'websites', $website)->column('id'));
        self::assertSame([$id], $ids("b-$suffix.example"));
        self::assertSame([$id], $ids("a-$suffix.example"));
        self::assertSame([], $ids("$suffix.example"), '只匹配整项');
        // 值里带逗号：MySQL FIND_IN_SET 不匹配；PostgreSQL、SQL Server 与 Java DbTypeEnum 的模板一样按子串匹配到
        self::assertSame(self::isPostgres() || self::isSqlServer() ? [$id] : [], $ids("a-$suffix.example,b-$suffix.example"));
        Db::table($conn, 'system_tenant')->where('id', '=', $id)->delete();
    }

    public function testReadCommittedTransaction(): void
    {
        if (!self::isPostgres()) {
            self::markTestSkipped('只在 PostgreSQL 运行：MySQL 的 SET TRANSACTION 在开启前执行，事务里查不到一次性的级别；SQL Server 默认就是 READ COMMITTED');
        }
        $conn = self::newConnection();
        $conn->execute('SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL REPEATABLE READ');
        $level = static fn(ConnectionInterface $tx): string => self::level($tx);
        self::assertSame('read committed', Transactions::run($conn, $level, Transactions::READ_COMMITTED));
        self::assertSame('repeatable read', Transactions::run($conn, $level), '只对本次事务生效');
        $conn->close();
    }

    private static function level(ConnectionInterface $tx): string
    {
        self::assertInstanceOf(PDOConnection::class, $tx);

        return (string) ($tx->query('SHOW transaction_isolation')[0]['transaction_isolation'] ?? '');
    }

    /** 子进程：取锁、报告、持有 1 秒后退出（连接随进程关闭）。 */
    private static function childScript(): string
    {
        return <<<'PHP'
            require 'vendor/autoload.php';
            $config = app\framework\config\YudaoConfig::fromEnv([
                'YUDAO_DATABASE_URL' => getenv('YUDAO_TEST_DATABASE_URL'),
                'YUDAO_REDIS_URL' => 'redis://127.0.0.1:1/0',
                'YUDAO_TIME_ZONE' => 'Asia/Shanghai',
            ]);
            $conn = app\framework\db\ConnectionFactory::connect($config);
            if (app\framework\db\NamedLock::get($conn, getenv('IT_LOCK_PREFIX'), getenv('IT_LOCK_KEY'), 0) !== 1) {
                fwrite(STDERR, "child could not lock\n");
                exit(1);
            }
            fwrite(STDOUT, "locked\n");
            fflush(STDOUT);
            sleep(1);
            PHP;
    }
}
