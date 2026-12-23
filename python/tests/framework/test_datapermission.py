from __future__ import annotations

import pytest
from sqlalchemy import BigInteger, Column, MetaData, Table, select
from sqlalchemy.dialects import mysql

from app.framework.datapermission import DataScope, DeptDataPermission

metadata = MetaData()
users = Table("system_users", metadata, Column("id", BigInteger), Column("dept_id", BigInteger))
dept = Table("system_dept", metadata, Column("id", BigInteger))


def sql(table: Table, condition: object) -> str:
    stmt = select(table.c.id).where(condition)  # type: ignore[arg-type]
    return str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True})).split("WHERE ", 1)[1]


def test_all_or_ignore_adds_no_condition() -> None:
    assert sql(users, DataScope.of(1, DeptDataPermission(all=True)).users(users)) == "true = 1"
    ignored = DataScope.ignore("跨租户访问")
    assert sql(dept, ignored.dept(dept)) == "true = 1"
    assert ignored.allows_dept(99) and ignored.allows_null_dept()


def test_dept_and_self_union_on_users() -> None:
    scope = DataScope.of(7, DeptDataPermission(include_self=True, dept_ids=(1, 2)))
    assert sql(users, scope.users(users)) == "system_users.dept_id IN (1, 2) OR system_users.id = 7"
    assert sql(dept, scope.dept(dept)) == "system_dept.id IN (1, 2)"
    assert scope.allows_dept(2) and not scope.allows_dept(3) and not scope.allows_null_dept()


def test_self_only_sees_no_dept_and_only_self_user() -> None:
    scope = DataScope.of(7, DeptDataPermission(include_self=True))
    assert sql(users, scope.users(users)) == "system_users.id = 7"
    assert sql(dept, scope.dept(dept)) == "false = 1"


def test_nothing_is_never_true() -> None:
    scope = DataScope.of(7, DeptDataPermission())
    assert sql(users, scope.users(users)) == "false = 1"


def test_null_dept_is_system_error_unless_all() -> None:
    """自定义范围含 null 成员：Java 拼部门条件时拆箱失败，按系统异常；另有全部数据权限时不拼条件、不报错。"""
    scope = DataScope.of(7, DeptDataPermission(include_self=True, dept_ids=(1, None)))
    for condition, table in ((scope.users, users), (scope.dept, dept)):
        with pytest.raises(RuntimeError, match="含 null"):
            condition(table)
    everything = DataScope.of(7, DeptDataPermission(all=True, dept_ids=(None,)))
    assert sql(users, everything.users(users)) == "true = 1"
