"""数据范围，对应 Java DataScopeEnum。"""

from __future__ import annotations

DATA_SCOPE_ALL = 1  # 全部数据权限
DATA_SCOPE_DEPT_CUSTOM = 2  # 指定部门数据权限
DATA_SCOPE_DEPT_ONLY = 3  # 部门数据权限
DATA_SCOPE_DEPT_AND_CHILD = 4  # 部门及以下数据权限
DATA_SCOPE_SELF = 5  # 仅本人数据权限
DATA_SCOPE_VALUES = (1, 2, 3, 4, 5)
