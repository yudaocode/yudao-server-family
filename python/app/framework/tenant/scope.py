"""访问带 tenant_id 的表时的租户作用域，对应 Java TenantContextHolder + TenantDatabaseInterceptor。

repository 函数通过参数接收 TenantScope，用 `where()` 给每张带租户的表加条件，插入时用 `insert_id()` 取租户编号。
租户不从 contextvars 隐式读取；忽略租户只能显式写 `TenantScope.ignore(原因)`。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, Table, true


@dataclass(frozen=True, slots=True)
class TenantScope:
    """按某个租户过滤与写入，或显式忽略租户。"""

    tenant_id: int | None
    reason: str = ""

    @classmethod
    def of(cls, tenant_id: int) -> TenantScope:
        return cls(tenant_id=tenant_id)

    @classmethod
    def ignore(cls, reason: str) -> TenantScope:
        """忽略租户（Java @TenantIgnore / TenantUtils.executeIgnore），reason 写明依据。"""
        if not reason:
            raise ValueError("忽略租户必须写明原因")
        return cls(tenant_id=None, reason=reason)

    @property
    def is_ignore(self) -> bool:
        return self.tenant_id is None

    def where(self, table: Table) -> ColumnElement[bool]:
        """`表.tenant_id = ?`；忽略租户时为恒真条件。联表时每张带租户的表都要调用一次。"""
        if self.tenant_id is None:
            return true()
        column: Any = table.c.tenant_id
        condition: ColumnElement[bool] = column == self.tenant_id
        return condition

    def insert_id(self) -> int:
        """插入带租户的表时写入的租户编号；忽略租户的作用域不能写带租户的表（Java 此时 NPE）。"""
        if self.tenant_id is None:
            raise RuntimeError(f"忽略租户（{self.reason}）时不能写入带租户的表")
        return self.tenant_id

    def __str__(self) -> str:
        return f"ignore({self.reason})" if self.tenant_id is None else f"tenant({self.tenant_id})"
