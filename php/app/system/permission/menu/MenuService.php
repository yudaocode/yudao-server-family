<?php

declare(strict_types=1);

namespace app\system\permission\menu;

use app\framework\common\exception\ServiceException;
use app\framework\db\Db;
use app\framework\db\Transactions;
use app\framework\security\LoginUser;
use app\framework\tenant\TenantScope;
use app\framework\web\binding\LongList;
use app\system\enums\ErrorCode;
use app\system\enums\MenuType;
use app\system\enums\RoleCode;
use app\system\permission\grant\PermissionRepository;
use app\system\permission\grant\PermissionService;
use think\db\ConnectionInterface;

/**
 * 菜单（Java MenuServiceImpl，system_menu 是 @TenantIgnore）。删除菜单时同时删除当前租户内的角色菜单授权。
 *
 * 与 Java 的差异：Java 菜单有 Spring Cache（permission_menu_ids），首版每次查库。
 */
final class MenuService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly PermissionRepository $repository,
        private readonly PermissionService $permissions,
    ) {}

    public function createMenu(?int $operator, MenuSaveReqVO $req): int
    {
        $this->validateMenu($req, null);

        return $this->repository->insertMenu($this->conn, ['id' => $req->id] + $req->withMenuProperty()->columns(), $operator);
    }

    /**
     * MenuServiceImpl#updateMenu：先看是否存在，再校验；只写非 null 的字段。
     */
    public function updateMenu(?int $operator, MenuSaveReqVO $req): void
    {
        if ($req->id === null || $this->repository->selectMenuById($this->conn, $req->id) === null) {
            throw ServiceException::of(ErrorCode::menuNotExists());
        }
        $this->validateMenu($req, $req->id);
        $values = array_filter($req->withMenuProperty()->columns(), static fn(mixed $value): bool => $value !== null);
        $this->repository->updateMenu($this->conn, $req->id, $values, $operator);
    }

    /**
     * MenuServiceImpl#deleteMenu（@Transactional）：先看子菜单再看是否存在；同一事务里删除当前租户的角色菜单授权。
     */
    public function deleteMenu(?int $operator, TenantScope $scope, int $id): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $scope, $id): void {
            if ($this->repository->selectMenuCountByParentId($conn, $id) > 0) {
                throw ServiceException::of(ErrorCode::menuExistsChildren());
            }
            if ($this->repository->selectMenuById($conn, $id) === null) {
                throw ServiceException::of(ErrorCode::menuNotExists());
            }
            $this->repository->deleteMenusByIds($conn, [$id], $operator);
            $this->permissions->processMenuDeleted($conn, $scope, $id);
        });
    }

    /**
     * MenuServiceImpl#deleteMenuList。ids 含 null 成员时，Java 检查子菜单（parent_id = NULL 计数为 0）、删除之后，在
     * processMenuDeleted(null) 的 @CacheEvict(key = "#menuId") 上因缓存键为 null 抛异常，整体回滚、按系统异常返回。
     */
    public function deleteMenuList(?int $operator, TenantScope $scope, LongList $ids): void
    {
        Transactions::run($this->conn, function (ConnectionInterface $conn) use ($operator, $scope, $ids): void {
            foreach ($ids->values as $id) {
                if ($this->repository->selectMenuCountByParentId($conn, $id) > 0) {
                    throw ServiceException::of(ErrorCode::menuExistsChildren());
                }
            }
            if ($ids->hasNull()) {
                throw new \RuntimeException('批量删除菜单的编号含 null（缓存键为 null）');
            }
            $this->repository->deleteMenusByIds($conn, $ids->values, $operator);
            foreach ($ids->values as $id) {
                $this->permissions->processMenuDeleted($conn, $scope, $id);
            }
        });
    }

    public function getMenu(int $id): ?MenuDO
    {
        return $this->repository->selectMenuById($this->conn, $id);
    }

    /**
     * MenuServiceImpl#getMenuListByTenant + MenuController 的 sort 排序：登录用户在自己的租户里是超级管理员时返回全部
     * （切换租户后也能看全部），否则只保留当前租户套餐里的菜单。
     *
     * @return list<MenuDO>
     */
    public function getMenuListByTenant(TenantScope $scope, ?LoginUser $user, ?string $name, ?int $status): array
    {
        $menus = $this->repository->selectMenuList($this->conn, $name, $status);
        $superAdmin = $user !== null
            && $this->permissions->hasAnyRoles(TenantScope::of($user->tenantId), $user->id, RoleCode::SUPER_ADMIN);
        if (!$superAdmin) {
            $allowed = array_flip(array_filter($this->permissions->getTenantMenuIds($this->conn, $scope), static fn(?int $id): bool => $id !== null));
            $menus = array_values(array_filter($menus, static fn(MenuDO $menu): bool => isset($allowed[$menu->id])));
        }
        usort($menus, static fn(MenuDO $a, MenuDO $b): int => $a->sort <=> $b->sort);

        return $menus;
    }

    private function validateMenu(MenuSaveReqVO $req, ?int $id): void
    {
        $this->validateParentMenu($req->parentId, $id);
        $found = $this->repository->selectMenuByParentIdAndName($this->conn, $req->parentId, $req->name);
        if ($found !== null && $found->id !== $id) {
            throw ServiceException::of(ErrorCode::menuNameDuplicate());
        }
        if ($req->componentName === null || !Db::hasText($req->componentName)) {
            return;
        }
        $found = $this->repository->selectMenuByComponentName($this->conn, $req->componentName);
        if ($found !== null && $found->id !== $id) {
            throw ServiceException::of(ErrorCode::menuComponentNameDuplicate());
        }
    }

    /**
     * MenuServiceImpl#validateParentMenu：父菜单存在，且是目录或菜单。
     */
    private function validateParentMenu(int $parentId, ?int $childId): void
    {
        if ($parentId === MenuDO::ID_ROOT) {
            return;
        }
        if ($parentId === $childId) {
            throw ServiceException::of(ErrorCode::menuParentError());
        }
        $parent = $this->repository->selectMenuById($this->conn, $parentId);
        if ($parent === null) {
            throw ServiceException::of(ErrorCode::menuParentNotExists());
        }
        if ($parent->type !== MenuType::DIR && $parent->type !== MenuType::MENU) {
            throw ServiceException::of(ErrorCode::menuParentNotDirOrMenu());
        }
    }
}
