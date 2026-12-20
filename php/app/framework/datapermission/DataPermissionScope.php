<?php

declare(strict_types=1);

namespace app\framework\datapermission;

use think\db\BaseQuery;

/**
 * 部门数据权限的作用域，对应 Java DeptDataPermissionRule 与 `@DataPermission(enable = false)`（php/AGENTS.md 第 6 节）。
 *
 * 只作用于 system_users（dept_id、id）和 system_dept（id），由这两个 Repository 显式拼条件，不做通用的 SQL 改写。
 * 条件形态与 Java 一致：all 为真不加条件；部门条件 `dept_col IN (...)` 与本人条件 `user_col = 登录用户` 取并集；
 * 两者都没有时恒为假（Java 生成 `null = null`）。查询、计数、更新与删除都加条件。不放进静态属性，每次显式传入。
 */
final readonly class DataPermissionScope
{
    private function __construct(
        private int $userId,
        private DeptDataPermission $permission,
        private bool $ignore,
        private string $reason,
    ) {}

    /**
     * 按登录管理员的部门数据权限过滤。
     */
    public static function of(int $userId, DeptDataPermission $permission): self
    {
        return new self($userId, $permission, false, '');
    }

    /**
     * 不过滤，reason 写明依据：Java `@DataPermission(enable = false)`、`DataPermissionUtils.executeIgnore`，或 Java
     * 规则本身不生效的情形（跨租户访问 skipPermissionCheck、非管理员）。
     */
    public static function ignore(string $reason): self
    {
        return new self(0, new DeptDataPermission(all: true), true, $reason);
    }

    public function isIgnore(): bool
    {
        return $this->ignore;
    }

    public function permission(): DeptDataPermission
    {
        return $this->permission;
    }

    public function userId(): int
    {
        return $this->userId;
    }

    /**
     * system_users 的条件：`dept_id IN (...) OR id = 登录用户`。table 为表名或别名。
     */
    public function users(BaseQuery $query, string $table): BaseQuery
    {
        return $this->apply($query, $table . '.dept_id', $table . '.id');
    }

    /**
     * system_dept 的条件：`id IN (...)`；没有本人列，只有「仅本人」权限时看不到任何部门。
     */
    public function dept(BaseQuery $query, string $table): BaseQuery
    {
        return $this->apply($query, $table . '.id', null);
    }

    /**
     * DeptServiceImpl#validateDeptListDataScope 的判定：部门是否在可操作范围内。
     */
    public function allowsDept(int $deptId): bool
    {
        return $this->ignore || $this->permission->all || in_array($deptId, $this->permission->deptIds, true);
    }

    /**
     * validateDeptListDataScope 对 null 部门编号的判定：只有跳过校验或全部数据权限时通过。
     */
    public function allowsNullDept(): bool
    {
        return $this->ignore || $this->permission->all;
    }

    public function __toString(): string
    {
        return $this->ignore ? 'ignore(' . $this->reason . ')' : 'dataPermission(user=' . $this->userId . ')';
    }

    private function apply(BaseQuery $query, string $deptColumn, ?string $userColumn): BaseQuery
    {
        if ($this->ignore || $this->permission->all) {
            return $query;
        }
        $deptIds = $this->permission->deptIds;
        $hasDept = $deptIds !== [];
        if ($hasDept && in_array(null, $deptIds, true)) {
            // DeptDataPermissionRule#buildDeptExpression 逐个 new LongValue(Long)，null 拆箱 NPE（Java 9be291b8 双库实跑，
            // e2e/tests/test_system_compat.py HistoricalNullSetTest#test_role_data_scope_dept_ids_with_null）
            throw new \RuntimeException('数据权限的部门编号含 null，拼接条件失败');
        }
        $hasUser = $this->permission->self && $userColumn !== null;
        if ($hasDept && $hasUser) {
            $userId = $this->userId;

            return $query->where(static function (BaseQuery $where) use ($deptColumn, $deptIds, $userColumn, $userId): void {
                $where->whereIn($deptColumn, $deptIds)->whereOr($userColumn, '=', $userId);
            });
        }
        if ($hasDept) {
            return $query->whereIn($deptColumn, $deptIds);
        }
        if ($hasUser) {
            return $query->where($userColumn, '=', $this->userId);
        }

        // 恒假，对应 Java 的 `null = null`
        return $query->whereRaw('1 = 0');
    }
}
