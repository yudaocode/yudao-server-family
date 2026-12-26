<?php

declare(strict_types=1);

namespace tests\Integration\framework;

use app\framework\db\SequenceCheck;
use tests\Integration\IntegrationTestCase;
use think\db\PDOConnection;

/**
 * PostgreSQL 序列只读检查（SequenceCheck）在受限账号、行级安全与非默认步长下的结论（33144e8 PHP 执行清单 R1-GLM-02/03、
 * R1-NEON-04）。业务序列不动：每个用例在本轮专用库里另建一个 schema，放同名的表与序列，检查用的连接 SET ROLE 到本用例建的
 * 无登录角色、search_path 指向该 schema（SequenceCheck 按 current_schema 列候选、同一 schema 解析序列）。MySQL 没有序列，
 * 检查返回空。
 */
final class SequenceCheckTest extends IntegrationTestCase
{
    private string $schema = '';

    private string $role = '';

    protected function setUp(): void
    {
        if (!self::isPostgres()) {
            return;
        }
        $suffix = self::suffix();
        $this->schema = 'it_seqcheck_' . $suffix;
        $admin = self::admin();
        $canCreateRole = $admin->query('SELECT 1 AS ok FROM pg_roles WHERE rolname = current_user AND (rolsuper OR rolcreaterole)') !== [];
        $this->role = $canCreateRole ? 'it_seqcheck_' . $suffix : '';
        $admin->execute("CREATE SCHEMA {$this->schema}");
        foreach (['system_tenant (id BIGINT)', 'system_role (tenant_id BIGINT)', 'system_users (tenant_id INT)',
            'system_oauth2_access_token (id BIGINT)', 'system_oauth2_refresh_token (id BIGINT)'] as $table) {
            $admin->execute("CREATE TABLE {$this->schema}.{$table}");
        }
        $admin->execute("INSERT INTO {$this->schema}.system_tenant VALUES (1), (166)");
        $admin->execute("INSERT INTO {$this->schema}.system_role VALUES (1), (166), (172)");
        $admin->execute("INSERT INTO {$this->schema}.system_users VALUES (1), (166)");
        $admin->execute("INSERT INTO {$this->schema}.system_oauth2_access_token VALUES (7)");
        $admin->execute("INSERT INTO {$this->schema}.system_oauth2_refresh_token VALUES (9)");
        $admin->execute("CREATE SEQUENCE {$this->schema}.system_tenant_seq");
        $admin->execute("SELECT setval('{$this->schema}.system_tenant_seq', 172)");
        $admin->execute("CREATE SEQUENCE {$this->schema}.system_oauth2_access_token_seq START 10");
        if ($this->role !== '') {
            $admin->execute("CREATE ROLE {$this->role} NOLOGIN");
            $admin->execute("GRANT USAGE ON SCHEMA {$this->schema} TO {$this->role}");
            $admin->execute("GRANT SELECT ON ALL TABLES IN SCHEMA {$this->schema} TO {$this->role}");
        }
    }

    protected function tearDown(): void
    {
        if ($this->schema === '') {
            return;
        }
        $admin = self::admin();
        $admin->execute("DROP SCHEMA {$this->schema} CASCADE");
        if ($this->role !== '') {
            $admin->execute("DROP OWNED BY {$this->role}");
            $admin->execute("DROP ROLE {$this->role}");
        }
    }

    private static function requirePostgres(): void
    {
        if (!self::isPostgres()) {
            self::markTestSkipped('MySQL 不运行：MySQL 用自增列，没有序列（检查返回空见 testMysqlHasNothingToCheck）');
        }
    }

    /** 受限账号的用例要另建角色；PG 兼容库的测试账号没有这个权限。 */
    private function requireRole(): void
    {
        self::requirePostgres();
        if ($this->role === '') {
            self::markTestSkipped('测试账号没有 CREATEROLE 权限，建不了受限角色');
        }
    }

    private static function admin(): PDOConnection
    {
        $conn = self::conn();
        self::assertInstanceOf(PDOConnection::class, $conn);

        return $conn;
    }

    /**
     * 以本用例的角色（$asRole）或建库账号检查本用例的 schema。
     *
     * @return array<string, array{sequence: string, used: int, next: ?int, unknown: ?string, lagging: bool, hidden: list<string>, unreadable: array<string, string>, effect: string}>
     */
    private function inspect(bool $asRole = true): array
    {
        $conn = self::newConnection();
        try {
            $conn->execute("SET search_path TO {$this->schema}");
            if ($asRole) {
                $conn->execute("SET ROLE {$this->role}");
            }
            $items = [];
            foreach (SequenceCheck::inspect($conn) as $item) {
                $items[$item['sequence']] = $item;
            }

            return $items;
        } finally {
            $conn->close();
        }
    }

    public function testMysqlHasNothingToCheck(): void
    {
        if (self::isPostgres()) {
            self::assertNotSame([], SequenceCheck::inspect(self::conn()));

            return;
        }
        self::assertSame([], SequenceCheck::inspect(self::conn()));
    }

    public function testOwnerSeesBothSequencesNormal(): void
    {
        self::requirePostgres();
        $items = $this->inspect(false);

        self::assertSame([173, 172, false], [$items['system_tenant_seq']['next'], $items['system_tenant_seq']['used'], $items['system_tenant_seq']['lagging']]);
        self::assertSame([10, 9, false], [$items['system_oauth2_access_token_seq']['next'], $items['system_oauth2_access_token_seq']['used'], $items['system_oauth2_access_token_seq']['lagging']]);
        foreach ($items as $item) {
            self::assertFalse(SequenceCheck::undetermined($item));
            self::assertStringEndsWith('，正常', SequenceCheck::describe($item));
        }
    }

    public function testBusinessSchemaAfterEmptySchemaIsNotReportedAsNormal(): void
    {
        self::requirePostgres();
        $conn = self::newConnection();
        $empty = $this->schema . '_empty';
        self::admin()->execute("CREATE SCHEMA {$empty}");
        try {
            $conn->execute("SET search_path TO {$empty}, {$this->schema}");
            $items = SequenceCheck::inspect($conn);
            self::assertCount(2, $items);
            foreach ($items as $item) {
                self::assertTrue(SequenceCheck::undetermined($item));
                self::assertSame('当前 schema 下找不到该序列', $item['unknown']);
            }
        } finally {
            $conn->close();
            self::admin()->execute("DROP SCHEMA {$empty}");
        }
    }

    public function testTenantPartitionWithRootOutsideCurrentSchema(): void
    {
        $this->requireRole();
        $admin = self::admin();
        $other = $this->schema . '_other';
        $admin->execute("CREATE SCHEMA {$other}");
        try {
            $admin->execute("CREATE TABLE {$other}.records (tenant_id bigint) PARTITION BY RANGE (tenant_id)");
            $admin->execute("CREATE TABLE {$this->schema}.local_records PARTITION OF {$other}.records DEFAULT");
            $admin->execute("INSERT INTO {$this->schema}.local_records VALUES (912345)");
            $admin->execute("GRANT SELECT ON {$this->schema}.local_records TO {$this->role}");
            $admin->execute("GRANT SELECT ON ALL SEQUENCES IN SCHEMA {$this->schema} TO {$this->role}");

            $tenant = $this->inspect()['system_tenant_seq'];
            self::assertSame([173, 912345, true], [$tenant['next'], $tenant['used'], $tenant['lagging']]);
        } finally {
            $admin->execute("DROP SCHEMA {$other} CASCADE");
        }
    }

    public function testUnreadableTableDoesNotAbortTheOtherChecks(): void
    {
        $this->requireRole();
        self::admin()->execute("REVOKE SELECT ON {$this->schema}.system_role FROM {$this->role}");
        self::admin()->execute("GRANT SELECT ON ALL SEQUENCES IN SCHEMA {$this->schema} TO {$this->role}");

        $items = $this->inspect();

        $tenant = $items['system_tenant_seq'];
        self::assertSame(['system_role'], array_keys($tenant['unreadable']));
        self::assertStringContainsString('42501', $tenant['unreadable']['system_role']);
        self::assertSame([173, 166, false], [$tenant['next'], $tenant['used'], $tenant['lagging']]);
        self::assertTrue(SequenceCheck::undetermined($tenant), '读不全候选表不算正常');
        self::assertStringContainsString('可见的已用编号 166，未判断；表 system_role（', SequenceCheck::describe($tenant));
        $token = $items['system_oauth2_access_token_seq'];
        self::assertSame([10, 9, false, []], [$token['next'], $token['used'], $token['lagging'], $token['unreadable']], '另一条序列照常检查');
        self::assertFalse(SequenceCheck::undetermined($token));
    }

    public function testCalledSequenceWithoutAnyPrivilegeIsNotReportedAsUncalled(): void
    {
        $this->requireRole();
        self::admin()->execute("SELECT setval('{$this->schema}.system_tenant_seq', 200)");

        $tenant = $this->inspect()['system_tenant_seq'];
        self::assertNull($tenant['next']);
        self::assertSame('账号既没有该序列的 SELECT 也没有 USAGE 权限，读不到序列状态', $tenant['unknown']);
        self::assertTrue(SequenceCheck::undetermined($tenant));
        self::assertStringNotContainsString('未取过号', SequenceCheck::describe($tenant));

        self::admin()->execute("GRANT USAGE ON SEQUENCE {$this->schema}.system_tenant_seq TO {$this->role}");
        $tenant = $this->inspect()['system_tenant_seq'];
        self::assertSame([201, null, false], [$tenant['next'], $tenant['unknown'], $tenant['lagging']], '只有 USAGE 时按 pg_sequences 读到已取过的号');
    }

    public function testUncalledSequenceWithUsageOnlyIsUndetermined(): void
    {
        $this->requireRole();
        self::admin()->execute("GRANT USAGE ON SEQUENCE {$this->schema}.system_oauth2_access_token_seq TO {$this->role}");

        $token = $this->inspect()['system_oauth2_access_token_seq'];
        self::assertNull($token['next']);
        self::assertSame('账号只有该序列的 USAGE 权限且序列未取过号，分不清下一个值', $token['unknown']);
        self::assertTrue(SequenceCheck::undetermined($token));
    }

    public function testLaggingUnderRowSecurityStillNamesHiddenTables(): void
    {
        $this->requireRole();
        $admin = self::admin();
        $admin->execute("GRANT SELECT ON ALL SEQUENCES IN SCHEMA {$this->schema} TO {$this->role}");
        $admin->execute("ALTER TABLE {$this->schema}.system_role ENABLE ROW LEVEL SECURITY");
        $admin->execute("CREATE POLICY it_visible ON {$this->schema}.system_role FOR SELECT TO {$this->role} USING (tenant_id < 167)");

        // 下一个值 167：可见最大 166，看不出落后，但不算正常
        $tenant = $this->inspect()['system_tenant_seq'];
        self::assertSame([173, 166, false, ['system_role']], [$tenant['next'], $tenant['used'], $tenant['lagging'], $tenant['hidden']]);
        $admin->execute("SELECT setval('{$this->schema}.system_tenant_seq', 166)");
        $tenant = $this->inspect()['system_tenant_seq'];
        self::assertSame([167, 166, false], [$tenant['next'], $tenant['used'], $tenant['lagging']]);
        self::assertTrue(SequenceCheck::undetermined($tenant));
        self::assertStringContainsString('下一个值 167，可见的已用编号 166，未判断；表 system_role 对当前账号启用了行级安全', SequenceCheck::describe($tenant));

        // 下一个值 2：可见的已用编号已经更大，判落后，同时列出受限的表
        $admin->execute("SELECT setval('{$this->schema}.system_tenant_seq', 1)");
        $tenant = $this->inspect()['system_tenant_seq'];
        self::assertSame([2, 166, true], [$tenant['next'], $tenant['used'], $tenant['lagging']]);
        self::assertFalse(SequenceCheck::undetermined($tenant));
        $text = SequenceCheck::describe($tenant);
        self::assertStringContainsString('下一个值 2 不大于可见的已用编号 166（实际只会更大）', $text);
        self::assertStringContainsString('；表 system_role 对当前账号启用了行级安全，已用编号只算到可见的行', $text);
    }

    public function testNonDefaultStepIsUndetermined(): void
    {
        self::requirePostgres();
        $admin = self::admin();
        // 没有 CREATEROLE 权限时只用建库账号检查
        $accounts = $this->role === '' ? [false] : [true, false];
        foreach ([5, -1] as $step) {
            // MogDB 不支持用 ALTER SEQUENCE 改步长，删掉重建；递减序列的默认上限是 -1，要写明范围
            $admin->execute("DROP SEQUENCE {$this->schema}.system_tenant_seq");
            $admin->execute("CREATE SEQUENCE {$this->schema}.system_tenant_seq INCREMENT BY {$step} MINVALUE 1 MAXVALUE 1000 START 172");
            if ($this->role !== '') {
                $admin->execute("GRANT SELECT ON ALL SEQUENCES IN SCHEMA {$this->schema} TO {$this->role}");
            }
            foreach ($accounts as $asRole) {
                $tenant = $this->inspect($asRole)['system_tenant_seq'];
                self::assertNull($tenant['next']);
                self::assertStringStartsWith('步长是 ' . $step . '，', (string) $tenant['unknown']);
                self::assertTrue(SequenceCheck::undetermined($tenant));
            }
        }
    }
}
