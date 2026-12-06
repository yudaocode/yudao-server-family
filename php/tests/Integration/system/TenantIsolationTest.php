<?php

declare(strict_types=1);

namespace tests\Integration\system;

use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\system\permission\PermissionService;
use app\system\tenant\TenantService;
use app\system\user\AdminUserService;
use tests\Integration\IntegrationTestCase;

/**
 * 带租户的表的两租户用例：同名用户、角色只在各自租户内可见（php/AGENTS.md 第 6、10 节）。
 */
final class TenantIsolationTest extends IntegrationTestCase
{
    public function testSameUsernameInTwoTenants(): void
    {
        $suffix = self::suffix();
        $tenantA = self::createTenant('it-a-' . $suffix);
        $tenantB = self::createTenant('it-b-' . $suffix);
        $userA = self::createUser($tenantA, 'itsame' . $suffix, 'passA123');
        $userB = self::createUser($tenantB, 'itsame' . $suffix, 'passB123');
        $users = self::make(AdminUserService::class);

        $foundA = $users->getUserByUsername(TenantScope::of($tenantA), 'itsame' . $suffix);
        $foundB = $users->getUserByUsername(TenantScope::of($tenantB), 'itsame' . $suffix);
        self::assertSame([$userA, $tenantA], [$foundA?->id, $foundA?->tenantId]);
        self::assertSame([$userB, $tenantB], [$foundB?->id, $foundB?->tenantId]);
        self::assertTrue($users->isPasswordMatch('passA123', (string) $foundA?->password));
        self::assertFalse($users->isPasswordMatch('passB123', (string) $foundA?->password));

        // 按编号查询同样受租户限制
        self::assertNull($users->getUser(TenantScope::of($tenantB), $userA));
        self::assertSame($userA, $users->getUser(TenantScope::of($tenantA), $userA)?->id);
        self::assertNull($users->getUserByUsername(TenantScope::of($tenantA), 'nobody' . $suffix));
    }

    public function testRolesFollowTenantOfMapping(): void
    {
        $suffix = self::suffix();
        $tenantA = self::createTenant('it-role-a-' . $suffix);
        $tenantB = self::createTenant('it-role-b-' . $suffix);
        $user = self::createUser($tenantA, 'itrole' . $suffix, 'pass1234');
        $conn = self::conn();
        $roleA = (int) Db::table($conn, 'system_role')->insertGetId([
            'name' => 'it', 'code' => 'it_a', 'sort' => 0, 'data_scope' => 1, 'data_scope_dept_ids' => '',
            'status' => 0, 'type' => 1, 'tenant_id' => $tenantA,
        ]);
        // 写成别的租户的映射：租户 A 看不到
        Db::table($conn, 'system_user_role')->insertAll([
            ['user_id' => $user, 'role_id' => $roleA, 'tenant_id' => $tenantA],
            ['user_id' => $user, 'role_id' => $roleA + 100000, 'tenant_id' => $tenantB],
        ]);
        $permissions = self::make(PermissionService::class);

        self::assertSame([$roleA], $permissions->getUserRoleIdListByUserId(TenantScope::of($tenantA), $user));
        self::assertSame([$roleA + 100000], $permissions->getUserRoleIdListByUserId(TenantScope::of($tenantB), $user));
        self::assertSame([], $permissions->getRoleList(TenantScope::of($tenantB), [$roleA]));
        self::assertSame(['it_a'], array_map(static fn($r) => $r->code, $permissions->getRoleList(TenantScope::of($tenantA), [$roleA])));
    }

    public function testTenantLookupIgnoresTenantColumn(): void
    {
        $suffix = self::suffix();
        $id = self::createTenant('it-lookup-' . $suffix, status: 1);
        $tenants = self::make(TenantService::class);

        self::assertSame($id, $tenants->getTenantByName('it-lookup-' . $suffix)?->id);
        self::assertNotContains($id, array_map(static fn($t) => $t->id, $tenants->getTenantListByStatus(0)));
    }
}
