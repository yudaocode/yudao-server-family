"""操作日志的类型与子类型文案，对应 Java LogRecordConstants（本阶段用到的部分）。"""

from __future__ import annotations

# ======================= SYSTEM_ROLE 角色 =======================
LOG_ROLE_TYPE = "SYSTEM 角色"
LOG_ROLE_CREATE_SUB_TYPE = "创建角色"
LOG_ROLE_UPDATE_SUB_TYPE = "更新角色"
LOG_ROLE_DELETE_SUB_TYPE = "删除角色"

# ======================= SYSTEM_USER 用户 =======================
LOG_USER_TYPE = "SYSTEM 用户"
LOG_USER_CREATE_SUB_TYPE = "创建用户"
LOG_USER_UPDATE_SUB_TYPE = "更新用户"
LOG_USER_DELETE_SUB_TYPE = "删除用户"
LOG_USER_UPDATE_PASSWORD_SUB_TYPE = "重置用户密码"
