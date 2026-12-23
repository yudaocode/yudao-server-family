<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\datapermission\DataPermissionScope;
use app\framework\datapermission\DeptDataPermission;
use app\framework\db\Db;
use app\framework\db\JsonLongSet;
use app\framework\tenant\TenantScope;
use app\system\dept\DeptRepository;
use app\system\permission\grant\PermissionService;
use tests\Integration\IntegrationTestCase;
use think\db\BaseQuery;
use think\db\Query;

/**
 * 部门数据权限（php/AGENTS.md 第 6 节）：PermissionServiceImpl#getDeptDataPermission 的多角色合并，以及
 * DeptDataPermissionRule 在部门表上生成的条件（真库执行）。
 */
final class DeptDataPermissionTest extends IntegrationTestCase
{
    public function testMergesRolesLikeJava(): void
    {
        $suffix = self::suffix();
        $tenant = self::createTenant('it-dp-' . $suffix);
        $scope = TenantScope::of($tenant);
        $deptA = $this->dept($tenant, 'A' . $suffix, 0);
        $deptA1 = $this->dept($tenant, 'A1' . $suffix, $deptA);
        $deptA11 = $this->dept($tenant, 'A11' . $suffix, $deptA1);
        $deptB = $this->dept($tenant, 'B' . $suffix, 0);
        $user = self::createUser($tenant, 'itdp' . $suffix, 'pass1234');
        Db::table(self::conn(), 'system_users')->where('id', '=', $user)->update(['dept_id' => $deptA]);
        $permissions = self::make(PermissionService::class);

        // 没有角色：仅本人
        self::assertEquals(new DeptDataPermission(self: true), $permissions->getDeptDataPermission($scope, $user));

        // 本部门及以下 + 自定义（B）+ 仅本人；停用角色不参与，未知的数据范围只记日志
        $this->grant($tenant, $user, 4, '');
        $this->grant($tenant, $user, 2, '[' . $deptB . ']');
        $this->grant($tenant, $user, 5, '');
        $this->grant($tenant, $user, 1, '', status: 1);
        $this->grant($tenant, $user, 9, '');
        $merged = $permissions->getDeptDataPermission($scope, $user);
        self::assertFalse($merged->all);
        self::assertTrue($merged->self);
        self::assertSame(JsonLongSet::hashSetOrder([$deptA1, $deptA11, $deptA, $deptB]), $merged->deptIds);

        // 真库过滤：部门表只按 id，不因「仅本人」放宽
        $repository = self::make(DeptRepository::class);
        $visible = array_map(static fn($dept): int => $dept->id, $repository->selectList(
            self::conn(),
            $scope,
            DataPermissionScope::of($user, $merged),
            null,
            null,
        ));
        sort($visible);
        self::assertSame([$deptA, $deptA1, $deptA11, $deptB], $visible);
        self::assertSame([], $repository->selectList(
            self::conn(),
            $scope,
            DataPermissionScope::of($user, new DeptDataPermission(self: true)),
            null,
            null,
        ));
        self::assertNull($repository->selectById(
            self::conn(),
            $scope,
            DataPermissionScope::of($user, new DeptDataPermission(deptIds: [$deptB])),
            $deptA,
        ));

        // 任一启用角色为全部数据权限
        $this->grant($tenant, $user, 1, '');
        self::assertTrue($permissions->getDeptDataPermission($scope, $user)->all);
    }

    public function testConditionShape(): void
    {
        $query = static fn(): BaseQuery => Db::table(self::conn(), 'system_users');
        $sql = static function (BaseQuery $query): string {
            self::assertInstanceOf(Query::class, $query);

            return (string) preg_replace('/\s+/', ' ', $query->buildSql(false));
        };
        $both = DataPermissionScope::of(7, new DeptDataPermission(self: true, deptIds: [3, 4]));
        $quoted = match (true) {
            self::isPostgres() => '"$1"',
            self::isSqlServer() => '[$1]',
            default => '`$1`',
        };
        self::assertStringEndsWith(
            'WHERE ' . preg_replace('/`(\w+)`/', $quoted, "`tenant_id` = '1' AND ( `system_users`.`dept_id` IN ('3','4') OR `system_users`.`id` = '7' )"),
            $sql($both->users($query()->where('tenant_id', '=', 1), 'system_users')),
        );
        self::assertStringContainsString('1 = 0', $sql(DataPermissionScope::of(7, new DeptDataPermission(self: true))
            ->dept($query(), 'system_dept')));
        self::assertStringNotContainsString('WHERE', $sql(DataPermissionScope::ignore('测试')->users($query(), 'system_users')));
        self::assertTrue(DataPermissionScope::of(7, new DeptDataPermission(all: true))->allowsNullDept());
        self::assertFalse(DataPermissionScope::of(7, new DeptDataPermission(deptIds: [3]))->allowsNullDept());
        self::assertTrue(DataPermissionScope::of(7, new DeptDataPermission(deptIds: [3]))->allowsDept(3));
    }

    private function dept(int $tenant, string $name, int $parent): int
    {
        return Db::insert(self::conn(), 'system_dept', [
            'name' => $name, 'parent_id' => $parent, 'sort' => 0, 'status' => 0, 'tenant_id' => $tenant,
        ]);
    }

    private function grant(int $tenant, int $user, int $dataScope, string $deptIds, int $status = 0): void
    {
        $role = Db::insert(self::conn(), 'system_role', [
            'name' => 'it', 'code' => 'it_' . self::suffix(), 'sort' => 0, 'data_scope' => $dataScope,
            'data_scope_dept_ids' => $deptIds, 'status' => $status, 'type' => 2, 'tenant_id' => $tenant,
        ]);
        Db::insert(self::conn(), 'system_user_role', ['user_id' => $user, 'role_id' => $role, 'tenant_id' => $tenant]);
    }
}
