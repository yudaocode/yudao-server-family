<?php

declare(strict_types=1);

namespace app\system\permission\role;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\db\Db;
use app\framework\db\JsonLongSet;
use app\framework\db\Transactions;
use app\framework\operatelog\LogDiff;
use app\framework\operatelog\OperateLogRecord;
use app\framework\operatelog\OperateLogRequest;
use app\framework\operatelog\OperateLogs;
use app\framework\operatelog\OperateLogWriter;
use app\framework\tenant\TenantScope;
use app\framework\web\binding\LongList;
use app\framework\web\PageParam;
use app\system\enums\DataScope;
use app\system\enums\ErrorCode;
use app\system\enums\RoleCode;
use app\system\enums\RoleType;
use app\system\permission\grant\PermissionRepository;
use app\system\permission\grant\PermissionService;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 角色（Java RoleServiceImpl）。创建、修改、删除带 `@LogRecord`：事务提交成功后写操作日志，回滚时不写。
 *
 * 与 Java 的差异：Java 角色有 Spring Cache（role），首版每次查库。
 */
final class RoleService
{
    public const string LOG_TYPE = 'SYSTEM 角色';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly PermissionRepository $repository,
        private readonly PermissionService $permissions,
        private readonly OperateLogWriter $logs,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * RoleController#createRole → RoleServiceImpl#createRole（@Transactional）：独立事务创建自定义角色，提交后写日志。
     */
    public function createAdminRole(OperateLogRequest $op, TenantScope $scope, RoleSaveReqVO $req): int
    {
        [$id, $record] = Transactions::run($this->conn, fn(ConnectionInterface $conn): array => $this->createRole($conn, $scope, $op->operator(), $req, null));
        OperateLogs::dispatch($this->logs, $this->logger, $scope->id(), $op, $record);

        return $id;
    }

    /**
     * RoleServiceImpl#createRole：在调用方事务里插入角色，返回编号与「创建角色」日志。type 为 null 时是自定义角色；
     * 数据范围固定为全部。
     *
     * @return array{0: int, 1: OperateLogRecord}
     */
    public function createRole(ConnectionInterface $conn, TenantScope $scope, ?int $operator, RoleSaveReqVO $req, ?int $type): array
    {
        $this->validateRoleDuplicate($conn, $scope, $req->name, $req->code, null);
        $id = $this->repository->insertRole($conn, $scope, [
            'id' => $req->id,
            'name' => $req->name,
            'code' => $req->code,
            'sort' => $req->sort,
            'status' => $req->status,
            'type' => $type ?? RoleType::CUSTOM,
            'remark' => $req->remark,
            'data_scope' => DataScope::ALL,
        ], $operator);

        return [$id, new OperateLogRecord(self::LOG_TYPE, '创建角色', $id, '创建了角色【' . $req->name . '】')];
    }

    /**
     * RoleServiceImpl#updateRole：日志的角色名取修改前的值，差异按 RoleSaveReqVO 的 @DiffLogField 比较修改前与请求。
     */
    public function updateRole(OperateLogRequest $op, TenantScope $scope, RoleSaveReqVO $req): void
    {
        $record = Transactions::run($this->conn, function (ConnectionInterface $conn) use ($op, $scope, $req): OperateLogRecord {
            $old = $this->validateRoleForUpdate($conn, $scope, $req->id);
            $this->validateRoleDuplicate($conn, $scope, $req->name, $req->code, $req->id);
            $this->repository->updateRole($conn, $scope, $old->id, array_filter([
                'name' => $req->name,
                'code' => $req->code,
                'sort' => $req->sort,
                'status' => $req->status,
                'remark' => $req->remark,
            ], static fn(mixed $value): bool => $value !== null), $op->operator());
            $diff = (new LogDiff())
                ->scalar('name', '角色名称', $old->name, $req->name)
                ->scalar('code', '角色标志', $old->code, $req->code)
                ->scalar('sort', '显示顺序', (string) $old->sort, (string) $req->sort)
                ->scalar('status', '状态', (string) $old->status, (string) $req->status)
                ->scalar('remark', '备注', $old->remark, $req->remark);

            return new OperateLogRecord(self::LOG_TYPE, '更新角色', $old->id, '更新了角色【' . $old->name . '】: ' . $diff);
        });
        OperateLogs::dispatch($this->logs, $this->logger, $scope->id(), $op, $record);
    }

    /**
     * RoleServiceImpl#updateRoleDataScope：deptIds 为 null（JSON 显式 null）时不改该列。含 null 成员时 Java 把 null 存进
     * JSON 列，这里不保存 null 成员，按系统异常拒绝（同 Go）。
     */
    public function updateRoleDataScope(?int $operator, TenantScope $scope, int $id, int $dataScope, ?LongList $deptIds): void
    {
        $this->validateRoleForUpdate($this->conn, $scope, $id);
        if ($deptIds !== null && $deptIds->hasNull()) {
            throw new \RuntimeException('数据权限部门含 null 成员（不保存 null）');
        }
        $values = ['data_scope' => $dataScope];
        if ($deptIds !== null) {
            $values['data_scope_dept_ids'] = JsonLongSet::encode($deptIds->values);
        }
        $this->repository->updateRole($this->conn, $scope, $id, $values, $operator);
    }

    /**
     * RoleServiceImpl#deleteRole：同一事务里删除角色及其用户、菜单授权，提交后写「删除角色」日志。
     */
    public function deleteRole(OperateLogRequest $op, TenantScope $scope, int $id): void
    {
        $record = Transactions::run($this->conn, function (ConnectionInterface $conn) use ($op, $scope, $id): OperateLogRecord {
            $role = $this->validateRoleForUpdate($conn, $scope, $id);
            $this->repository->deleteRolesByIds($conn, $scope, [$id], $op->operator());
            $this->permissions->processRoleDeleted($conn, $scope, $id);

            return new OperateLogRecord(self::LOG_TYPE, '删除角色', $id, '删除了角色【' . $role->name . '】');
        });
        OperateLogs::dispatch($this->logs, $this->logger, $scope->id(), $op, $record);
    }

    /**
     * RoleServiceImpl#deleteRoleList：没有操作日志。null 成员：Java 按顺序校验到 null 报「角色不存在」，之前的成员照常校验。
     */
    public function deleteRoleList(?int $operator, TenantScope $scope, LongList $ids): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $scope, $ids): void {
            foreach ($ids->beforeNull() as $id) {
                $this->validateRoleForUpdate($conn, $scope, $id);
            }
            if ($ids->hasNull()) {
                throw ServiceException::of(ErrorCode::roleNotExists());
            }
            $this->repository->deleteRolesByIds($conn, $scope, $ids->values, $operator);
            foreach ($ids->values as $id) {
                $this->permissions->processRoleDeleted($conn, $scope, $id);
            }
        });
    }

    public function getRole(TenantScope $scope, int $id): ?RoleDO
    {
        return $this->repository->selectRoleById($this->conn, $scope, $id);
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<RoleDO>}
     */
    public function getRolePage(TenantScope $scope, PageParam $page, ?string $name, ?string $code, ?int $status, array $createTime): array
    {
        return $this->repository->selectRolePage($this->conn, $scope, $page, $name, $code, $status, $createTime);
    }

    /**
     * 开启的角色，按 sort 稳定排序（RoleController#getSimpleRoleList）。
     *
     * @return list<RoleDO>
     */
    public function getSimpleRoleList(TenantScope $scope): array
    {
        $roles = $this->repository->selectRolesByStatus($this->conn, $scope, CommonStatus::ENABLE);
        usort($roles, static fn(RoleDO $a, RoleDO $b): int => $a->sort <=> $b->sort);

        return $roles;
    }

    /**
     * RoleServiceImpl#validateRoleList：每个角色存在且开启。
     *
     * @param list<int> $ids
     */
    public function validateRoleList(ConnectionInterface $conn, TenantScope $scope, array $ids): void
    {
        if ($ids === []) {
            return;
        }
        $byId = [];
        foreach ($this->repository->selectRolesByIds($conn, $scope, $ids) as $role) {
            $byId[$role->id] = $role;
        }
        foreach ($ids as $id) {
            $role = $byId[$id] ?? throw ServiceException::of(ErrorCode::roleNotExists());
            if ($role->status !== CommonStatus::ENABLE) {
                throw ServiceException::of(ErrorCode::roleIsDisable(), $role->name);
            }
        }
    }

    /**
     * RoleServiceImpl#validateRoleDuplicate：super_admin 标识不能用；名字重复；标识非空时不能重复。
     */
    private function validateRoleDuplicate(ConnectionInterface $conn, TenantScope $scope, string $name, string $code, ?int $id): void
    {
        if ($code === RoleCode::SUPER_ADMIN) {
            throw ServiceException::of(ErrorCode::roleAdminCodeError(), $code);
        }
        $found = $this->repository->selectRoleByColumn($conn, $scope, 'name', $name);
        if ($found !== null && $found->id !== $id) {
            throw ServiceException::of(ErrorCode::roleNameDuplicate(), $name);
        }
        if (!Db::hasText($code)) {
            return;
        }
        $found = $this->repository->selectRoleByColumn($conn, $scope, 'code', $code);
        if ($found !== null && $found->id !== $id) {
            throw ServiceException::of(ErrorCode::roleCodeDuplicate(), $code);
        }
    }

    /**
     * RoleServiceImpl#validateRoleForUpdate：存在且不是系统内置角色。
     */
    private function validateRoleForUpdate(ConnectionInterface $conn, TenantScope $scope, ?int $id): RoleDO
    {
        $role = $id === null ? null : $this->repository->selectRoleById($conn, $scope, $id);
        if ($role === null) {
            throw ServiceException::of(ErrorCode::roleNotExists());
        }
        if ($role->type === RoleType::SYSTEM) {
            throw ServiceException::of(ErrorCode::roleCanNotUpdateSystemTypeRole());
        }

        return $role;
    }
}
