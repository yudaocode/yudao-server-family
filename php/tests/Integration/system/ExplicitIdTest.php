<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\db\Transactions;
use app\framework\operatelog\OperateLogRequest;
use app\system\tenant\TenantManageService;
use app\system\tenant\TenantPackageRepository;
use app\system\tenant\TenantSaveReqVO;
use tests\Integration\IntegrationTestCase;
use think\db\ConnectionInterface;
use think\db\exception\DbException;
use think\db\PDOConnection;

/**
 * 显式主键（php/AGENTS.md 第 13 节）：Db::insertRow 返回实际落盘的主键，不依赖 ThinkORM insertGetId 的返回值；创建租户
 * 用请求的编号建管理员角色与账号，失败时整体回滚。另记录本库 insertGetId 对显式编号与 0 的实际返回值（写到 STDERR）。
 */
final class ExplicitIdTest extends IntegrationTestCase
{
    private const string TABLE = 'system_post';

    public function testInsertRowReturnsPersistedKey(): void
    {
        self::skipOnPostgres('显式编号照写是 MySQL 自增主键的行为；PostgreSQL 上序列覆盖请求的编号（同 Java），见 testPostgresSequenceOverridesRequestedId');
        $conn = self::conn();
        $now = self::make(YudaoConfig::class)->now();

        // 前提：id 为 0 时自增依赖 sql_mode 不含 NO_AUTO_VALUE_ON_ZERO（MySQL 默认不含；含时 0 会作为主键写入）
        self::assertStringNotContainsString('NO_AUTO_VALUE_ON_ZERO', self::scalar('SELECT @@SESSION.sql_mode'));

        // ThinkORM 原样的返回值，只作观察记录（不断言、Db::insertRow 不依赖它）：落盘主键以查库为准
        $explicit = self::freeId(self::TABLE);
        $explicitRow = self::post();
        $rawExplicit = Db::insert($conn, self::TABLE, ['id' => $explicit] + $explicitRow);
        $zeroRow = self::post();
        $rawZero = Db::insert($conn, self::TABLE, ['id' => 0] + $zeroRow);
        fwrite(STDERR, sprintf(
            "ThinkORM insertGetId：显式 id=%d 返回 %d；id=0 返回 %d，落盘 %s\n",
            $explicit,
            $rawExplicit,
            $rawZero,
            var_export(self::idByCode($zeroRow['code']), true),
        ));
        self::assertSame($explicit, self::idByCode($explicitRow['code']));

        // 显式编号：返回请求的编号，库里就是这一行
        $requested = self::freeId(self::TABLE);
        $row = self::post();
        self::assertSame($requested, Db::insertRow($conn, self::TABLE, ['id' => $requested] + $row, null, $now));
        self::assertSame($requested, self::idByCode($row['code']));

        // 0 与 null：自增，返回值就是落盘的主键
        foreach ([0, null] as $value) {
            $auto = self::post();
            $id = Db::insertRow($conn, self::TABLE, ['id' => $value] + $auto, null, $now);
            self::assertSame(self::idByCode($auto['code']), $id);
            self::assertNotSame(0, $id);
        }

        // 主键冲突：写库失败，原行不变，新行没有写入
        $duplicate = self::post();
        try {
            Db::insertRow($conn, self::TABLE, ['id' => $requested] + $duplicate, null, $now);
            self::fail('主键冲突应当失败');
        } catch (DbException $e) {
            self::assertStringContainsString('Duplicate', $e->getMessage());
        }
        self::assertNull(self::idByCode($duplicate['code']));
        self::assertSame($requested, self::idByCode($row['code']));

        // 负数编号：照写后按系统异常（Java 回填生成键越界）；不在事务里时行保留，在事务里随之回滚
        $negative = -random_int(1_000, 9_000_000);
        $kept = self::post();
        try {
            Db::insertRow($conn, self::TABLE, ['id' => $negative] + $kept, null, $now);
            self::fail('负数编号应按系统异常');
        } catch (\RuntimeException $e) {
            self::assertStringContainsString('负数主键', $e->getMessage());
        }
        self::assertSame($negative, self::idByCode($kept['code']));
        Db::table($conn, self::TABLE)->where('id', '=', $negative)->delete();
        $rolledBack = self::post();
        try {
            Transactions::run($conn, static fn(ConnectionInterface $tx): int => Db::insertRow($tx, self::TABLE, ['id' => $negative] + $rolledBack, null, $now));
            self::fail('负数编号应按系统异常');
        } catch (\RuntimeException $e) {
            self::assertStringContainsString('负数主键', $e->getMessage());
        }
        self::assertNull(self::idByCode($rolledBack['code']));
    }

    /**
     * PostgreSQL：主键一律取 `表名_seq` 的 nextval（Java IdType.INPUT + @KeySequence，SelectKeyGenerator 插入前覆盖），
     * 请求的编号、0、null、负数都不生效，返回值是落盘的序列值；刷新令牌取访问令牌的序列（@KeySequence 登记）。
     */
    public function testPostgresSequenceOverridesRequestedId(): void
    {
        if (!self::isPostgres()) {
            self::markTestSkipped('MySQL 不运行：PostgreSQL 序列主键');
        }
        $conn = self::conn();
        $now = self::make(YudaoConfig::class)->now();
        foreach ([self::freeId(self::TABLE), 0, null, -random_int(1_000, 9_000_000)] as $requested) {
            $row = self::post();
            // 序列从未取过时 is_called 为假，下一个值就是 last_value
            $before = (int) self::scalar('SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM system_post_seq');
            $id = Db::insertRow($conn, self::TABLE, ['id' => $requested] + $row, null, $now);
            self::assertSame($id, self::idByCode($row['code']), '返回值就是落盘的主键');
            self::assertGreaterThan($before, $id, '取自序列');
            self::assertNotSame($requested, $id);
        }
        // 事务回滚时行不在，序列值不回退（PostgreSQL 序列不随事务回滚）
        $rolledBack = self::post();
        $taken = 0;
        try {
            Transactions::run($conn, static function (ConnectionInterface $tx) use ($rolledBack, $now, &$taken): never {
                $taken = Db::insertRow($tx, self::TABLE, $rolledBack, null, $now);
                throw new \DomainException('回滚');
            });
        } catch (\DomainException) {
        }
        self::assertNull(self::idByCode($rolledBack['code']));
        self::assertGreaterThanOrEqual($taken, (int) self::scalar('SELECT last_value FROM system_post_seq'));
        // 刷新令牌与访问令牌共用 system_oauth2_access_token_seq
        $access = (int) self::scalar('SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM system_oauth2_access_token_seq');
        self::assertSame($access + 1, Db::nextId($conn, 'system_oauth2_refresh_token'));
        self::assertSame($access + 1, (int) self::scalar('SELECT last_value FROM system_oauth2_access_token_seq'));
    }

    public function testExplicitTenantIdOwnsAdminRowsAndRollsBack(): void
    {
        self::skipOnPostgres('请求的租户编号在 PostgreSQL 上被序列覆盖（同 Java），用例按请求编号查回；序列主键见 testPostgresSequenceOverridesRequestedId，事务回滚见 DatabaseBehaviourTest');
        $conn = self::conn();
        $service = self::make(TenantManageService::class);
        $op = new OperateLogRequest(1, 2, 'POST', '/admin-api/system/tenant/create', '127.0.0.1', 'it');
        $clean = self::insertPackage('[]');

        // 成功：角色、账号、用户角色、联系人都在请求的编号下
        $requested = self::freeId('system_tenant');
        $body = self::tenantBody($requested, $clean);
        self::assertSame($requested, $service->createTenant($op, TenantSaveReqVO::fromJson($body)));
        $tenant = Db::table($conn, 'system_tenant')->where('id', '=', $requested)->find();
        self::assertIsArray($tenant);
        $user = Db::table($conn, 'system_users')->where('username', '=', $body->username)->find();
        self::assertIsArray($user);
        self::assertSame([(string) $requested, (string) $user['id']], [(string) $user['tenant_id'], (string) $tenant['contact_user_id']]);
        self::assertSame(1, Db::table($conn, 'system_role')->where('tenant_id', '=', $requested)->count());
        self::assertSame(1, Db::table($conn, 'system_user_role')->where('tenant_id', '=', $requested)->where('user_id', '=', $user['id'])->count());

        // 套餐菜单含 null 的历史数据：写租户管理员角色菜单失败，租户行、角色、账号都回滚
        $withNull = self::insertPackage('[null, 1]');
        self::assertSame([null, 1], self::make(TenantPackageRepository::class)->selectById($conn, $withNull)?->menuIds);
        $failed = self::freeId('system_tenant');
        $failedBody = self::tenantBody($failed, $withNull);
        try {
            $service->createTenant($op, TenantSaveReqVO::fromJson($failedBody));
            self::fail('套餐菜单含 null 时应当失败');
        } catch (\RuntimeException $e) {
            // 这条消息来自 PHP 在写 system_role_menu 之前的守卫（roleMenuIds），不是数据库；守卫对应的库约束见下方
            self::assertStringContainsString("Column 'menu_id' cannot be null", $e->getMessage());
        }
        // 有意义的回滚断言是租户行与角色行：二者都在写角色菜单之前插入
        self::assertSame(0, Db::table($conn, 'system_tenant')->where('id', '=', $failed)->count());
        self::assertSame(0, Db::table($conn, 'system_role')->where('tenant_id', '=', $failed)->count());
        // 账号在写角色菜单之后才建，这里只确认没有遗留
        self::assertSame(0, Db::table($conn, 'system_users')->where('username', '=', $failedBody->username)->count());
    }

    /**
     * roleMenuIds 守卫对应的数据库事实：menu_id 为 NOT NULL，严格模式下插入 NULL 由数据库拒绝（Java insertBatch 的失败原因）。
     */
    public function testRoleMenuNullIsRejectedByDatabase(): void
    {
        self::skipOnPostgres('验证 MySQL 严格模式（sql_mode）下多行 INSERT 的 NULL；PostgreSQL 没有非严格模式');
        $conn = self::conn();
        self::assertSame('NO', self::scalar('SELECT IS_NULLABLE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() '
            . "AND TABLE_NAME = 'system_role_menu' AND COLUMN_NAME = 'menu_id'"));
        self::assertStringContainsString('STRICT_TRANS_TABLES', self::scalar('SELECT @@SESSION.sql_mode'));

        $roleId = self::freeId('system_role');
        try {
            // 多行 INSERT（同 rewriteBatchedStatements 改写后的 insertBatch）：非严格模式下 NULL 会被改成 0，严格模式报错
            Db::table($conn, 'system_role_menu')->insertAll([
                ['role_id' => $roleId, 'menu_id' => 1, 'tenant_id' => 1],
                ['role_id' => $roleId, 'menu_id' => null, 'tenant_id' => 1],
            ]);
            self::fail('menu_id 为 NULL 应由数据库拒绝');
        } catch (DbException $e) {
            self::assertStringContainsString("Column 'menu_id' cannot be null", $e->getMessage());
        }
        self::assertSame(0, Db::table($conn, 'system_role_menu')->where('role_id', '=', $roleId)->count());
    }

    private static function scalar(string $sql): string
    {
        $conn = self::conn();
        self::assertInstanceOf(PDOConnection::class, $conn);
        $row = $conn->query($sql)[0] ?? [];

        return (string) (array_values($row)[0] ?? '');
    }

    private static function freeId(string $table): int
    {
        return (int) Db::table(self::conn(), $table)->max('id') + 1_000_000 + random_int(0, 900_000);
    }

    /**
     * 一行岗位，岗位编码每次不同（按编码查回落盘的主键）。
     *
     * @return array{code: string, name: string, sort: int, status: int, tenant_id: int}
     */
    private static function post(): array
    {
        return ['code' => 'it_id_' . self::suffix(), 'name' => 'it 显式编号', 'sort' => 0, 'status' => 0, 'tenant_id' => 1];
    }

    private static function idByCode(string $code): ?int
    {
        $ids = Db::table(self::conn(), self::TABLE)->where('code', '=', $code)->column('id');

        return $ids === [] ? null : (int) reset($ids);
    }

    private static function insertPackage(string $menuIds): int
    {
        // system_tenant_package.creator 为 NOT NULL，不带操作人的 Db::insert 写 NULL，夹具显式写列默认值
        return Db::insert(self::conn(), 'system_tenant_package', [
            'creator' => '', 'name' => 'it 套餐 ' . self::suffix(), 'status' => 0, 'remark' => '', 'menu_ids' => $menuIds,
        ]);
    }

    private static function tenantBody(int $id, int $packageId): \stdClass
    {
        $suffix = self::suffix();

        return (object) [
            'id' => $id, 'name' => 'it-explicit-' . $suffix, 'contactName' => 'it', 'status' => 0, 'websites' => [],
            'packageId' => $packageId, 'expireTime' => 4070908800000, 'accountCount' => 5,
            'username' => 'itex' . $suffix, 'password' => 'pass1234',
        ];
    }
}
