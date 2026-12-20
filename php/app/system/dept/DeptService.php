<?php

declare(strict_types=1);

namespace app\system\dept;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\datapermission\DataPermissionScope;
use app\framework\tenant\TenantScope;
use app\framework\web\binding\LongList;
use app\system\enums\ErrorCode;
use think\db\ConnectionInterface;

/**
 * 部门（Java DeptServiceImpl）。
 *
 * 与 Java 的差异：不实现 `dept_children_ids` 缓存（Java 用 Redis 缓存子部门编号，增删改时整体失效），每次查库
 * （php/AGENTS.md 第 9 节「部门子树每次查库」）。
 */
final class DeptService
{
    /** Java 遍历父子部门时的上限 Short.MAX_VALUE。 */
    private const int MAX_DEPTH = 32767;

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly DeptRepository $repository,
    ) {}

    public function createDept(TenantScope $tenant, DataPermissionScope $data, ?int $operator, DeptSaveReqVO $req): int
    {
        $parentId = $req->parentIdOrRoot();
        $this->validateParentDept($tenant, $data, null, $parentId);
        $this->validateDeptNameUnique($tenant, $data, null, $parentId, $req->name);

        return $this->repository->insert($this->conn, $tenant, [
            'id' => $req->id,
            'name' => $req->name,
            'parent_id' => $parentId,
            'sort' => $req->sort,
            'leader_user_id' => $req->leaderUserId,
            'phone' => $req->phone,
            'email' => $req->email,
            'status' => $req->status,
        ], $operator);
    }

    /**
     * DeptServiceImpl#updateDept：只写非 null 的字段（updateById）；id 为 null 时 MyBatis-Plus 不更新任何行。
     */
    public function updateDept(TenantScope $tenant, DataPermissionScope $data, ?int $operator, DeptSaveReqVO $req): void
    {
        $parentId = $req->parentIdOrRoot();
        $this->validateDeptExists($tenant, $data, $req->id);
        $this->validateParentDept($tenant, $data, $req->id, $parentId);
        $this->validateDeptNameUnique($tenant, $data, $req->id, $parentId, $req->name);
        if ($req->id === null) {
            return;
        }
        $values = ['name' => $req->name, 'parent_id' => $parentId, 'sort' => $req->sort, 'status' => $req->status];
        foreach (['leader_user_id' => $req->leaderUserId, 'phone' => $req->phone, 'email' => $req->email] as $column => $value) {
            if ($value !== null) {
                $values[$column] = $value;
            }
        }
        $this->repository->updateById($this->conn, $tenant, $data, $req->id, $values, $operator);
    }

    public function deleteDept(TenantScope $tenant, DataPermissionScope $data, ?int $operator, int $id): void
    {
        $this->validateDeptExists($tenant, $data, $id);
        if ($this->repository->selectCountByParentId($this->conn, $tenant, $data, $id) > 0) {
            throw ServiceException::of(ErrorCode::deptExitsChildren());
        }
        $this->repository->deleteByIds($this->conn, $tenant, $data, [$id], $operator);
    }

    /**
     * DeptServiceImpl#deleteDeptList：先按顺序校验每个部门在数据权限范围内（跨租户访问与关闭数据权限时跳过；null 成员
     * 只在全部数据权限时通过，否则报「部门(null)不在…」），再逐个检查子部门（null 按 parent_id = NULL 计数为 0），
     * 删除时 null 成员匹配不到行。
     */
    public function deleteDeptList(TenantScope $tenant, DataPermissionScope $data, ?int $operator, LongList $ids): void
    {
        $before = $ids->beforeNull();
        foreach ($before as $id) {
            if (!$data->allowsDept($id)) {
                throw ServiceException::of(ErrorCode::deptNotInScope(), $id);
            }
        }
        if ($ids->hasNull() && !$data->allowsNullDept()) {
            throw ServiceException::of(ErrorCode::deptNotInScope(), 'null');
        }
        foreach (array_slice($ids->values, count($before)) as $id) {
            if (!$data->allowsDept($id)) {
                throw ServiceException::of(ErrorCode::deptNotInScope(), $id);
            }
        }
        foreach ($ids->values as $id) {
            if ($this->repository->selectCountByParentId($this->conn, $tenant, $data, $id) > 0) {
                throw ServiceException::of(ErrorCode::deptExitsChildren());
            }
        }
        $this->repository->deleteByIds($this->conn, $tenant, $data, $ids->values, $operator);
    }

    public function getDept(TenantScope $tenant, DataPermissionScope $data, int $id): ?DeptDO
    {
        return $this->repository->selectById($this->conn, $tenant, $data, $id);
    }

    /**
     * DeptServiceImpl#getDeptList(reqVO)：按 sort 稳定排序。
     *
     * @return list<DeptDO>
     */
    public function getDeptList(TenantScope $tenant, DataPermissionScope $data, ?string $name, ?int $status): array
    {
        $rows = $this->repository->selectList($this->conn, $tenant, $data, $name, $status);
        usort($rows, static fn(DeptDO $a, DeptDO $b): int => $a->sort <=> $b->sort);

        return $rows;
    }

    /**
     * DeptService#getDeptMap。
     *
     * @param list<int> $ids
     * @return array<int, DeptDO>
     */
    public function getDeptMap(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data, array $ids): array
    {
        $result = [];
        foreach ($this->repository->selectByIds($conn, $tenant, $data, array_values(array_unique($ids))) as $dept) {
            $result[$dept->id] = $dept;
        }

        return $result;
    }

    /**
     * DeptServiceImpl#getChildDeptList：逐层取子部门。
     *
     * @param list<int> $ids
     * @return list<DeptDO>
     */
    public function getChildDeptList(TenantScope $tenant, DataPermissionScope $data, array $ids): array
    {
        $children = [];
        $parentIds = $ids;
        for ($i = 0; $i < self::MAX_DEPTH; $i++) {
            $rows = $this->repository->selectListByParentIds($this->conn, $tenant, $data, $parentIds);
            if ($rows === []) {
                break;
            }
            array_push($children, ...$rows);
            $parentIds = array_map(static fn(DeptDO $dept): int => $dept->id, $rows);
        }

        return $children;
    }

    /**
     * DeptServiceImpl#getChildDeptIdListFromCache（@DataPermission(enable = false)），不缓存。
     *
     * @return list<int>
     */
    public function getChildDeptIdList(TenantScope $tenant, int $id): array
    {
        $children = $this->getChildDeptList($tenant, DataPermissionScope::ignore('DeptServiceImpl#getChildDeptIdListFromCache @DataPermission(enable = false)'), [$id]);

        return array_map(static fn(DeptDO $dept): int => $dept->id, $children);
    }

    /**
     * DeptServiceImpl#validateDeptList：每个部门存在且开启。
     *
     * @param list<int> $ids
     */
    public function validateDeptList(ConnectionInterface $conn, TenantScope $tenant, DataPermissionScope $data, array $ids): void
    {
        if ($ids === []) {
            return;
        }
        $depts = $this->getDeptMap($conn, $tenant, $data, $ids);
        foreach ($ids as $id) {
            $dept = $depts[$id] ?? null;
            if ($dept === null) {
                throw ServiceException::of(ErrorCode::deptNotFound());
            }
            if ($dept->status !== CommonStatus::ENABLE) {
                throw ServiceException::of(ErrorCode::deptNotEnable(), $dept->name);
            }
        }
    }

    private function validateDeptExists(TenantScope $tenant, DataPermissionScope $data, ?int $id): void
    {
        if ($id === null) {
            return;
        }
        if ($this->repository->selectById($this->conn, $tenant, $data, $id) === null) {
            throw ServiceException::of(ErrorCode::deptNotFound());
        }
    }

    /**
     * DeptServiceImpl#validateParentDept：父部门存在，且不能是自己或自己的子部门。
     */
    private function validateParentDept(TenantScope $tenant, DataPermissionScope $data, ?int $id, int $parentId): void
    {
        if ($parentId === DeptDO::PARENT_ID_ROOT) {
            return;
        }
        if ($id === $parentId) {
            throw ServiceException::of(ErrorCode::deptParentError());
        }
        $parent = $this->repository->selectById($this->conn, $tenant, $data, $parentId);
        if ($parent === null) {
            throw ServiceException::of(ErrorCode::deptParentNotExits());
        }
        if ($id === null) {
            return;
        }
        for ($i = 0; $i < self::MAX_DEPTH; $i++) {
            $parentId = $parent->parentId;
            if ($parentId === $id) {
                throw ServiceException::of(ErrorCode::deptParentIsChild());
            }
            if ($parentId === DeptDO::PARENT_ID_ROOT) {
                break;
            }
            $parent = $this->repository->selectById($this->conn, $tenant, $data, $parentId);
            if ($parent === null) {
                break;
            }
        }
    }

    private function validateDeptNameUnique(TenantScope $tenant, DataPermissionScope $data, ?int $id, int $parentId, string $name): void
    {
        $found = $this->repository->selectByParentIdAndName($this->conn, $tenant, $data, $parentId, $name);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::deptNameDuplicate());
        }
    }
}
