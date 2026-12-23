<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\config\YudaoConfig;
use app\framework\db\ConnectionFactory;
use app\framework\db\Db;
use app\framework\db\NamedLock;
use app\framework\redis\RedisConnection;
use app\framework\tenant\TenantScope;
use app\system\social\provider\CurlSocialHttp;
use app\system\social\provider\RedisSocialStateStore;
use app\system\social\provider\SocialPlatformClient;
use app\system\social\SocialClientService;
use app\system\social\SocialUserRepository;
use app\system\social\SocialUserService;
use app\system\user\AdminUserRepository;
use Psr\Log\AbstractLogger;
use Psr\Log\NullLogger;
use tests\Integration\IntegrationTestCase;
use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * 同一社交身份（平台 + openid）并发首次保存只得到一行（SocialUserService::saveAuthUser 与绑定事务的身份命名锁）。
 * system_social_user 只有普通索引 idx_type_openid，Java authSocialUser 先查后插，并发时可能重复。顺序用触发器与命名锁
 * 固定，不靠 sleep：两个子进程各用独立连接保存，第一个在 INSERT 里停住（已持身份锁），确认第二个在等身份锁后再放行。
 * 「停在哪条语句的锁等待上」查 information_schema.PROCESSLIST（同一账号的线程不需要 PROCESS 权限；语句文本带绑定后的
 * 参数值，按本用例随机的 openid 与闸门锁名认出子进程）。
 */
final class SocialUserSaveLockTest extends IntegrationTestCase
{
    private const int TYPE = 20;

    /** @var list<array{process: resource, stdout: resource, stderr: resource}> */
    private array $children = [];

    private string $openid = '';

    private string $trigger = '';

    protected function setUp(): void
    {
        $this->openid = 'it-lock-' . self::suffix();
        $this->trigger = 'it_social_lock_' . self::suffix();
    }

    protected function tearDown(): void
    {
        foreach ($this->children as $child) {
            proc_terminate($child['process']);
            fclose($child['stdout']);
            fclose($child['stderr']);
            proc_close($child['process']);
        }
        $conn = self::pdo();
        if (!self::isPostgres() && !self::isSqlServer()) {
            $conn->execute('DROP TRIGGER IF EXISTS `' . $this->trigger . '`');
        }
        Db::table($conn, SocialUserRepository::TABLE)->where('openid', '=', $this->openid)->update(['deleted' => 1]);
    }

    public function testConcurrentFirstSavesProduceOneRow(): void
    {
        self::onlyMySql('子进程停在锁等待上的观测点是 MySQL PROCESSLIST 的 User lock（PostgreSQL 的等待是轮询 pg_try_advisory_lock，没有等待状态可查）；跨连接互斥、限时与释放返回值由 NamedLockTest 在两种库上覆盖');
        $conn = self::pdo();
        $tenantId = self::createTenant('it-social-lock-' . self::suffix());
        $gate = 'it-social-gate-' . self::suffix();
        // 第一个保存（昵称 first）在 INSERT 时等测试持有的闸门锁
        $conn->execute('CREATE TRIGGER `' . $this->trigger . '` BEFORE INSERT ON ' . SocialUserRepository::TABLE . ' FOR EACH ROW BEGIN '
            . 'IF NEW.openid = ' . self::literal($this->openid) . " AND NEW.nickname = 'first' THEN "
            . 'DO GET_LOCK(' . self::literal($gate) . ', 60); DO RELEASE_LOCK(' . self::literal($gate) . '); END IF; END');
        self::assertSame(1, (int) $conn->query('SELECT GET_LOCK(?, 0) AS v', [$gate])[0]['v']);
        try {
            $first = $this->startChild($tenantId, 'first');
            // 触发器里等闸门锁：语句文本是外层 INSERT（带 openid）或触发器里的 GET_LOCK（带闸门锁名）
            $firstThread = $this->waitLockWait($first, fn(string $info): bool => str_contains($info, $gate)
                || (stripos(ltrim($info), 'INSERT') === 0 && str_contains($info, $this->openid)));
            self::assertSame($firstThread, $this->mysqlIdentityLockHolder(), '第一个保存在 INSERT 时持有身份锁');
            $second = $this->startChild($tenantId, 'second');
            // 第二个查找前就在等身份锁（没有锁的旧实现此时查不到行，会插入第二行）
            $this->waitLockWait($second, $this->identityLockWait(...));
        } finally {
            $conn->query('SELECT RELEASE_LOCK(?) AS v', [$gate]);
        }
        $a = $this->finishChild($first);
        $b = $this->finishChild($second);
        self::assertArrayHasKey('id', $a, (string) json_encode($a));
        self::assertSame($a, $b, '两次保存是同一行');
        self::assertSame([[(string) $a['id'], 'second']], $this->rows($tenantId), '只有一行，后到的请求更新了它');
    }

    /**
     * 绑定事务的做法：持身份锁到提交之后。另一个保存在提交前等锁，提交后查到这一行并更新，不另插一行。
     */
    public function testSaveWaitsForLockHeldUntilCommit(): void
    {
        self::onlyMySql('子进程停在锁等待上的观测点是 MySQL PROCESSLIST 的 User lock（PostgreSQL 的等待是轮询 pg_try_advisory_lock，没有等待状态可查）；跨连接互斥、限时与释放返回值由 NamedLockTest 在两种库上覆盖');
        $conn = self::pdo();
        $tenantId = self::createTenant('it-social-lock-' . self::suffix());
        $repository = self::make(SocialUserRepository::class);
        $repository->lockIdentity($conn, self::TYPE, $this->openid);
        try {
            $conn->startTrans();
            $id = $repository->insert($conn, TenantScope::of($tenantId), [
                'type' => self::TYPE, 'openid' => $this->openid, 'raw_token_info' => '{}', 'nickname' => 'holder', 'avatar' => null,
                'raw_user_info' => '{}', 'code' => '',
            ], null);
            $child = $this->startChild($tenantId, 'waiter');
            $this->waitLockWait($child, $this->identityLockWait(...));
            $conn->commit();
        } catch (\Throwable $e) {
            $conn->rollback();

            throw $e;
        } finally {
            $repository->unlockIdentity($conn, self::TYPE, $this->openid);
        }
        self::assertSame(['id' => $id], $this->finishChild($child));
        self::assertSame([[(string) $id, 'waiter']], $this->rows($tenantId));
    }

    /**
     * 保存已提交之后释放身份锁失败：照常返回已保存的结果、记警告，行已提交、锁已不在；保存本身失败时仍抛原异常。
     * 释放失败用两种真实情形制造：本连接已不持有锁（释放返回 NULL），以及连接被服务端断开（释放查询出错；MySQL、SQL Server KILL，
     * PostgreSQL pg_terminate_backend）。
     */
    public function testUnlockFailureAfterCommitKeepsResult(): void
    {
        $tenantId = self::createTenant('it-social-lock-' . self::suffix());
        $tenant = TenantScope::of($tenantId);
        $repository = self::make(SocialUserRepository::class);
        $insert = fn(ConnectionInterface $conn, string $nickname): int => $repository->insert($conn, $tenant, [
            'type' => self::TYPE, 'openid' => $this->openid, 'raw_token_info' => '{}', 'nickname' => $nickname, 'avatar' => null,
            'raw_user_info' => '{}', 'code' => '',
        ], null);
        $kill = static function (ConnectionInterface $conn): void {
            self::assertInstanceOf(PDOConnection::class, $conn);
            if (self::isPostgres()) {
                self::pdo()->query('SELECT pg_terminate_backend(?) AS killed', [(int) $conn->query('SELECT pg_backend_pid() AS id')[0]['id']]);
            } else {
                $id = (int) $conn->query(self::isSqlServer() ? 'SELECT @@SPID AS id' : 'SELECT CONNECTION_ID() AS id')[0]['id'];
                self::pdo()->execute('KILL ' . $id);
            }
        };

        // 本连接在 action 里已放掉锁：RELEASE_LOCK 返回 NULL
        [$service, $conn, $logger] = $this->isolatedService();
        $id = $this->withIdentityLock($service, function () use ($insert, $conn, $repository): int {
            $id = $insert($conn, 'released');
            $repository->unlockIdentity($conn, self::TYPE, $this->openid);

            return $id;
        });
        self::assertSame([[(string) $id, 'released']], $this->rows($tenantId));
        self::assertSame([['warning', '社交用户已保存，释放身份锁失败，锁随连接关闭释放', \RuntimeException::class]], $logger->records);

        // 写入自动提交后连接被断开：释放查询出错，结果照常返回，锁随连接关闭释放
        [$service, $conn, $logger] = $this->isolatedService();
        $second = $this->withIdentityLock($service, function () use ($insert, $conn, $kill): int {
            $id = $insert($conn, 'killed');
            $kill($conn);

            return $id;
        });
        self::assertSame([[(string) $id, 'released'], [(string) $second, 'killed']], $this->rows($tenantId));
        self::assertCount(1, $logger->records);
        self::assertSame('warning', $logger->records[0][0]);
        self::assertNotSame(\RuntimeException::class, $logger->records[0][2], '连接断开时是查询异常，不是 RELEASE_LOCK 的返回值');
        self::assertFalse($this->identityLockHeld());

        // action 自身失败、连接也已断开：抛原异常，不被释放失败掩盖
        [$service, $conn, $logger] = $this->isolatedService();
        try {
            $this->withIdentityLock($service, static function () use ($conn, $kill): int {
                $kill($conn);
                if ($conn instanceof PDOConnection) {
                    throw new \DomainException('保存失败');
                }

                return 0;
            });
            self::fail('应抛出原异常');
        } catch (\DomainException $e) {
            self::assertSame('保存失败', $e->getMessage());
        }
        self::assertSame([], $logger->records);
        self::assertFalse($this->identityLockHeld());
    }

    /**
     * 用独立连接与记录日志的 logger 装配一个 SocialUserService（同 app/provider.php；保存社交用户不发平台请求）。
     *
     * @return array{0: SocialUserService, 1: ConnectionInterface, 2: object{records: list<array{0: mixed, 1: string, 2: string}>}}
     */
    private function isolatedService(): array
    {
        self::container()->instance(SocialPlatformClient::class, new SocialPlatformClient(
            new CurlSocialHttp(),
            new RedisSocialStateStore(self::make(RedisConnection::class)),
            new NullLogger(),
            '',
        ));
        $conn = ConnectionFactory::connect(self::make(YudaoConfig::class));
        $logger = new class extends AbstractLogger {
            /** @var list<array{0: mixed, 1: string, 2: string}> */
            public array $records = [];

            public function log($level, string|\Stringable $message, array $context = []): void
            {
                $exception = $context['exception'] ?? '';
                $this->records[] = [$level, (string) $message, is_string($exception) ? $exception : ''];
            }
        };
        $service = new SocialUserService(
            $conn,
            self::make(SocialUserRepository::class),
            self::make(SocialClientService::class),
            self::make(AdminUserRepository::class),
            self::make(RedisConnection::class),
            $logger,
        );

        return [$service, $conn, $logger];
    }

    /**
     * 调用 SocialUserService 私有的 withIdentityLock（锁本用例的 openid）。
     *
     * @template T
     * @param \Closure(): T $action
     * @return T
     */
    private function withIdentityLock(SocialUserService $service, \Closure $action): mixed
    {
        return (new \ReflectionMethod(SocialUserService::class, 'withIdentityLock'))->invoke($service, self::TYPE, $this->openid, $action);
    }

    private static function pdo(): PDOConnection
    {
        $conn = self::conn();
        self::assertInstanceOf(PDOConnection::class, $conn);

        return $conn;
    }

    /** 正在执行的语句是本用例 openid 的身份锁 GET_LOCK（PROCESSLIST 的语句文本带绑定后的参数值）。 */
    private function identityLockWait(string $info): bool
    {
        return stripos(ltrim($info), 'SELECT GET_LOCK') === 0 && str_contains($info, 'yudao:social_user:') && str_contains($info, $this->openid);
    }

    /** MySQL：身份锁当前持有者的连接编号（未被持有时为 0）。 */
    private function mysqlIdentityLockHolder(): int
    {
        $rows = self::pdo()->query('SELECT IS_USED_LOCK(' . NamedLock::MYSQL_NAME . ') AS holder', [
            SocialUserRepository::IDENTITY_LOCK_PREFIX,
            SocialUserRepository::identityKey(self::TYPE, $this->openid),
        ]);

        return (int) ($rows[0]['holder'] ?? 0);
    }

    /** 身份锁是否被某个连接持有。 */
    private function identityLockHeld(): bool
    {
        return self::namedLockHeld(SocialUserRepository::IDENTITY_LOCK_PREFIX, SocialUserRepository::identityKey(self::TYPE, $this->openid));
    }

    /**
     * @return list<array{0: string, 1: string}>
     */
    private function rows(int $tenantId): array
    {
        $rows = Db::table(self::conn(), SocialUserRepository::TABLE)->where('tenant_id', '=', $tenantId)->where('type', '=', self::TYPE)
            ->where('openid', '=', $this->openid)->where('deleted', '=', 0)->order('id')->field('id, nickname')->select()->toArray();

        return array_values(array_map(static fn(array $row): array => [(string) $row['id'], (string) $row['nickname']], $rows));
    }

    /** 本用例生成的名字（只含字母、数字、`-`、`_`）写成 SQL 字面量。 */
    private static function literal(string $text): string
    {
        self::assertMatchesRegularExpression('#^[\w-]+$#', $text);

        return "'" . $text . "'";
    }

    /**
     * @return array{process: resource, stdout: resource, stderr: resource}
     */
    private function startChild(int $tenantId, string $nickname): array
    {
        $process = proc_open(
            [PHP_BINARY, dirname(__DIR__, 2) . '/fixtures/system/social/save_child.php', (string) $tenantId, (string) self::TYPE, $this->openid, $nickname],
            [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']],
            $pipes,
        );
        self::assertIsResource($process);
        fclose($pipes[0]);
        $child = ['process' => $process, 'stdout' => $pipes[1], 'stderr' => $pipes[2]];
        $this->children[] = $child;

        return $child;
    }

    /**
     * 等子进程结束，返回它输出的 JSON。
     *
     * @param array{process: resource, stdout: resource, stderr: resource} $child
     * @return array<string, mixed>
     */
    private function finishChild(array $child): array
    {
        $this->children = array_values(array_filter($this->children, static fn(array $c): bool => $c['process'] !== $child['process']));
        $out = (string) stream_get_contents($child['stdout']);
        $err = (string) stream_get_contents($child['stderr']);
        fclose($child['stdout']);
        fclose($child['stderr']);
        $code = proc_close($child['process']);
        self::assertSame(0, $code, '子进程退出码 ' . $code . '：' . $err);
        $result = json_decode($out, true);
        self::assertIsArray($result, '子进程输出：' . $out . $err);

        return $result;
    }

    /**
     * 等子进程停在用户锁等待上：PROCESSLIST 里恰有一个线程状态为 User lock（在等 GET_LOCK）且正在执行的语句文本满足 matches。
     * 返回该线程的连接编号。
     *
     * @param array{process: resource, stdout: resource, stderr: resource} $child
     * @param \Closure(string): bool $matches
     */
    private function waitLockWait(array $child, \Closure $matches): int
    {
        $conn = self::pdo();
        $deadline = microtime(true) + 30;
        while (true) {
            $waiting = $conn->query("SELECT ID AS id, INFO AS info FROM information_schema.PROCESSLIST WHERE STATE = 'User lock'");
            $rows = array_values(array_filter($waiting, static fn(array $row): bool => is_string($row['info']) && $matches($row['info'])));
            if (count($rows) === 1) {
                return (int) $rows[0]['id'];
            }
            self::assertSame([], $rows, '只应有一个线程在等这把锁');
            if (!proc_get_status($child['process'])['running']) {
                self::fail('子进程没有在锁上等待就结束了：' . stream_get_contents($child['stdout']) . stream_get_contents($child['stderr']));
            }
            self::assertLessThan($deadline, microtime(true), '子进程 30 秒内没有在锁上等待（等锁线程：' . json_encode($waiting) . '）');
            usleep(20_000);
        }
    }
}
