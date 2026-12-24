"""各角色数据范围的合并，对照 Java PermissionServiceImpl#getDeptDataPermission（9be291b8）。"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from app.framework.datapermission import DeptDataPermission
from app.framework.tenant import TenantScope
from app.system.permission import repository
from app.system.permission.service import PermissionService
from app.system.user import repository as user_repository

SCOPE = TenantScope.of(1)
DEPT = 10


class Store:
    """替身数据库与部门服务；user_reads 记录查用户的次数。"""

    def __init__(self) -> None:
        self.user_reads = 0

    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[Store]:
        yield self

    async def get_child_dept_ids(self, _: Any, scope: TenantScope, dept_id: int) -> list[int]:
        assert (scope, dept_id) == (SCOPE, DEPT)
        return [11, 12]


def _role(data_scope: int | None, dept_ids: list[int | None] | None = None, status: int = 0) -> dict[str, Any]:
    return {"id": 1, "code": "r", "status": status, "data_scope": data_scope, "data_scope_dept_ids": dept_ids}


async def _permission(
    monkeypatch: pytest.MonkeyPatch, roles: list[dict[str, Any]], user: dict[str, Any] | None
) -> tuple[DeptDataPermission, int]:
    store = Store()

    async def select_user_role_ids(*_: Any) -> list[int]:
        return [1]

    async def select_roles_by_ids(*_: Any) -> list[dict[str, Any]]:
        return roles

    async def select_by_id(*_: Any) -> dict[str, Any] | None:
        store.user_reads += 1
        return user

    monkeypatch.setattr(repository, "select_user_role_ids", select_user_role_ids)
    monkeypatch.setattr(repository, "select_roles_by_ids", select_roles_by_ids)
    monkeypatch.setattr(user_repository, "select_by_id", select_by_id)
    service = PermissionService(cast(Any, store), cast(Any, store))
    return await service.get_dept_data_permission(SCOPE, 9), store.user_reads


SELF = DeptDataPermission(include_self=True)
NOTHING = DeptDataPermission()


@pytest.mark.parametrize(
    ("roles", "dept_id", "expected", "user_reads"),
    [
        # 没有启用的角色：只能看自己
        ([], DEPT, SELF, 0),
        ([_role(1, status=1)], DEPT, SELF, 0),
        # 有角色但范围为 null 或不认识：什么都看不到，不会退回「只看自己」
        ([_role(None)], DEPT, NOTHING, 0),
        ([_role(9)], DEPT, NOTHING, 0),
        # 自定义范围为空时仍含本部门；null 成员原样保留
        ([_role(2, [])], DEPT, DeptDataPermission(dept_ids=(DEPT,)), 1),
        ([_role(2, None)], None, NOTHING, 1),
        ([_role(2, [20])], None, DeptDataPermission(dept_ids=(20,)), 1),
        ([_role(2, [None])], DEPT, DeptDataPermission(dept_ids=(None, DEPT)), 1),
        # 用户没有部门：本部门、本部门及以下都不加部门
        ([_role(3), _role(4)], None, NOTHING, 1),
        ([_role(4)], DEPT, DeptDataPermission(dept_ids=(11, 12, DEPT)), 1),
        # 多个角色取并集，全部与仅本人并存时两个标记都在；用户只查一次
        ([_role(1), _role(5)], DEPT, DeptDataPermission(all=True, include_self=True), 0),
        (
            [_role(5), _role(None), _role(3), _role(2, [20])],
            DEPT,
            DeptDataPermission(include_self=True, dept_ids=(DEPT, 20)),
            1,
        ),
    ],
)
async def test_merge_role_data_scopes(
    monkeypatch: pytest.MonkeyPatch,
    roles: list[dict[str, Any]],
    dept_id: int | None,
    expected: DeptDataPermission,
    user_reads: int,
) -> None:
    got, reads = await _permission(monkeypatch, roles, {"dept_id": dept_id})
    assert (got.all, got.include_self, set(got.dept_ids)) == (
        expected.all,
        expected.include_self,
        set(expected.dept_ids),
    )
    assert reads == user_reads


async def test_missing_user_is_system_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Java getUser(userId).getDeptId() 空指针；不需要部门的范围不查用户，不报错。"""
    with pytest.raises(RuntimeError, match="用户不存在"):
        await _permission(monkeypatch, [_role(3)], None)
    got, reads = await _permission(monkeypatch, [_role(5)], None)
    assert (got, reads) == (SELF, 0)
