<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\job\JobHandlerRegistry;
use app\system\job\DemoJob;
use app\system\job\TokenCleanJob;
use app\system\oauth2\OAuth2TokenRepository;
use tests\Integration\IntegrationTestCase;

/**
 * system 的两个定时任务处理器（Java TokenCleanJob、DemoJob）在真库上的结果。令牌清理删除全库过期 14 天的令牌，用例只断言
 * 自己插入的行；用户统计与库里此刻的真实计数比较。
 */
final class SystemJobTest extends IntegrationTestCase
{
    /** @var array<string, list<int>> */
    private array $inserted = [];

    protected function tearDown(): void
    {
        foreach ($this->inserted as $table => $ids) {
            Db::table(self::conn(), $table)->whereIn('id', $ids)->delete();
        }
        $this->inserted = [];
    }

    public function testRegisteredInSameScheduler(): void
    {
        $registry = self::make(JobHandlerRegistry::class);
        self::assertSame(['jobLogCleanJob', 'accessLogCleanJob', 'errorLogCleanJob', 'tokenCleanJob', 'demoJob'], $registry->names());
        self::assertInstanceOf(TokenCleanJob::class, $registry->get('tokenCleanJob'));
        self::assertInstanceOf(DemoJob::class, $registry->get('demoJob'));
    }

    public function testTokenCleanDeletesExpiredRowsOfAllTenants(): void
    {
        $config = self::make(YudaoConfig::class);
        // 截止值：当前墙上时间减 14 天；截止前 30 秒的删除（含已逻辑删除的行与别的租户），截止后 2 分钟的保留
        $wall = new \DateTimeImmutable($config->now()->format('Y-m-d H:i:s'), new \DateTimeZone('UTC'));
        $old = $wall->sub(new \DateInterval('P14D'))->modify('-30 seconds')->format('Y-m-d H:i:s');
        $fresh = $wall->sub(new \DateInterval('P14D'))->modify('+2 minutes')->format('Y-m-d H:i:s');
        $token = static fn(): string => bin2hex(random_bytes(16));
        $rows = [
            OAuth2TokenRepository::REFRESH => static fn(string $t, int $tenant): array => [
                'user_id' => 1, 'refresh_token' => $token(), 'user_type' => 2, 'client_id' => 'default', 'expires_time' => $t, 'tenant_id' => $tenant,
            ],
            OAuth2TokenRepository::ACCESS => static fn(string $t, int $tenant): array => [
                'user_id' => 1, 'user_type' => 2, 'user_info' => '{}', 'access_token' => $token(), 'refresh_token' => $token(),
                'client_id' => 'default', 'expires_time' => $t, 'tenant_id' => $tenant,
            ],
        ];
        $ids = [];
        foreach ($rows as $table => $row) {
            $olds = [Db::insert(self::conn(), $table, $row($old, 1)), Db::insert(self::conn(), $table, $row($old, 121))];
            $deleted = Db::insert(self::conn(), $table, $row($old, 1));
            Db::table(self::conn(), $table)->where('id', '=', $deleted)->update(['deleted' => 1]);
            $keep = Db::insert(self::conn(), $table, $row($fresh, 1));
            $this->inserted[$table] = [...$olds, $deleted, $keep];
            $ids[$table] = [[...$olds, $deleted], $keep];
        }

        $result = self::make(TokenCleanJob::class)->execute(null);
        self::assertSame(1, preg_match('/^定时执行清理刷新令牌数量 (\d+) 个，访问令牌数量 (\d+) 个$/u', $result, $counts), $result);
        self::assertGreaterThanOrEqual(3, (int) ($counts[1] ?? 0));
        self::assertGreaterThanOrEqual(3, (int) ($counts[2] ?? 0));
        foreach ($ids as $table => [$olds, $keep]) {
            $left = array_map(static fn(array $row): int => (int) $row['id'], array_values(
                Db::table(self::conn(), $table)->whereIn('id', [...$olds, $keep])->select()->toArray(),
            ));
            self::assertSame([$keep], $left, $table);
        }
    }

    public function testDemoJobCountsUsersPerTenant(): void
    {
        $suffix = self::suffix();
        // 停用的租户也统计（getTenantIdList 不看状态），已删除的租户与已删除的用户不算
        $disabled = self::createTenant('it-demo-disabled-' . $suffix, 1);
        $removed = self::createTenant('it-demo-removed-' . $suffix);
        $this->inserted['system_tenant'] = [$disabled, $removed];
        Db::table(self::conn(), 'system_tenant')->where('id', '=', $removed)->update(['deleted' => 1]);
        $users = [self::createUser($disabled, 'itdemo1' . $suffix, 'pass1234'), self::createUser($disabled, 'itdemo2' . $suffix, 'pass1234')];
        $gone = self::createUser($disabled, 'itdemo3' . $suffix, 'pass1234');
        Db::table(self::conn(), 'system_users')->where('id', '=', $gone)->update(['deleted' => 1]);
        $this->inserted['system_users'] = [...$users, $gone];

        $result = self::make(DemoJob::class)->execute(null);
        self::assertNotNull($result);
        $decoded = json_decode($result, true, 512, JSON_THROW_ON_ERROR);
        self::assertIsArray($decoded);

        $tenantIds = array_map(intval(...), array_values(Db::table(self::conn(), 'system_tenant')->where('deleted', '=', 0)->order('id')->column('id')));
        $expected = [];
        foreach ($tenantIds as $tenantId) {
            $count = (int) Db::table(self::conn(), 'system_users')->where('tenant_id', '=', $tenantId)->where('deleted', '=', 0)->count();
            $expected[$tenantId] = '用户数量：' . $count;
        }
        self::assertEquals($expected, $decoded);
        self::assertSame('用户数量：2', $decoded[$disabled]);
        self::assertArrayNotHasKey($removed, $decoded);
        // 键的顺序同 ConcurrentHashMap 依次放入后的遍历顺序，值是 JSON 字符串
        self::assertSame(DemoJob::toJson($expected), $result);
    }
}
