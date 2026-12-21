"""部门数据权限，对应 Java yudao-spring-boot-starter-biz-data-permission 的 DeptDataPermissionRule 与
`@DataPermission(enable = false)`，以及 DeptDataPermissionRespDTO。

只作用于 system_users（dept_id、id）和 system_dept（id），由 repository 显式拼条件，不做通用的 SQL 改写。条件形态与
Java 一致：
- all 为真：不加条件；
- 部门条件 `dept_col IN (...)` 与本人条件 `user_col = 登录用户` 取并集；
- 两者都没有时恒为假（Java 生成 `null = null`）。
Java 的规则对查询、更新、删除都生效，repository 同样在查询、计数、更新与删除上加条件。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import ColumnElement, Table, false, or_, true

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DeptDataPermission:
    """DeptDataPermissionRespDTO：all 可查看全部，include_self 可查看自己，dept_ids 可查看的部门。

    dept_ids 可以含 None：Java 角色的自定义范围（`Set<Long>` JSON 列）允许 null 成员，原样并进来。"""

    all: bool = False
    include_self: bool = False
    dept_ids: tuple[int | None, ...] = ()


@dataclass(frozen=True, slots=True)
class DataScope:
    """repository 的数据范围参数：按登录管理员的部门数据权限过滤，或显式不过滤（写明原因）。"""

    user_id: int | None
    permission: DeptDataPermission
    reason: str = ""

    @classmethod
    def of(cls, user_id: int, permission: DeptDataPermission) -> DataScope:
        return cls(user_id=user_id, permission=permission)

    @classmethod
    def ignore(cls, reason: str) -> DataScope:
        """不过滤：Java `@DataPermission(enable = false)`、`DataPermissionUtils.executeIgnore`，或规则本身不生效
        （跨租户访问 skipPermissionCheck、非管理员、未登录）。"""
        if not reason:
            raise ValueError("忽略数据权限必须写明原因")
        return cls(user_id=None, permission=DeptDataPermission(all=True), reason=reason)

    @property
    def is_ignore(self) -> bool:
        return self.user_id is None

    def users(self, table: Table) -> ColumnElement[bool]:
        """system_users 的条件：`dept_id IN (...) OR id = 登录用户`。"""
        return self._condition(table, "dept_id", "id")

    def dept(self, table: Table) -> ColumnElement[bool]:
        """system_dept 的条件：`id IN (...)`；没有本人列，只有「仅本人」权限时看不到任何部门。"""
        return self._condition(table, "id", None)

    def _condition(self, table: Table, dept_column: str, user_column: str | None) -> ColumnElement[bool]:
        permission = self.permission
        if self.is_ignore or permission.all:
            return true()
        conditions: list[ColumnElement[bool]] = []
        if permission.dept_ids:
            if None in permission.dept_ids:
                # DeptDataPermissionRule#buildDeptExpression 用 LongValue::new 转换成员，null 拆箱时 NPE（系统异常）
                raise RuntimeError("部门数据权限的部门编号含 null（Java LongValue 拆箱 NPE）")
            conditions.append(table.c[dept_column].in_(list(permission.dept_ids)))
        if permission.include_self and user_column is not None:
            conditions.append(table.c[user_column] == self.user_id)
        if not conditions:
            if permission.dept_ids or permission.include_self:
                logger.warning("数据权限没有可用条件，按无权查看处理", extra={"userId": self.user_id})
            return false()
        return conditions[0] if len(conditions) == 1 else or_(*conditions)

    def allows_null_dept(self) -> bool:
        """DeptServiceImpl#validateDeptListDataScope 对 null 部门编号的判定：只有跳过校验或全部数据权限时通过。"""
        return self.is_ignore or self.permission.all

    def allows_dept(self, dept_id: int) -> bool:
        """DeptServiceImpl#validateDeptListDataScope：部门是否在可操作范围内。"""
        return self.is_ignore or self.permission.all or dept_id in self.permission.dept_ids
