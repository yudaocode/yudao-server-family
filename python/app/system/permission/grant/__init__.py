"""角色菜单与用户角色的授权，对应 Java PermissionServiceImpl 的 assign 方法，见同包 service。"""

from app.system.permission.grant.service import PermissionGrantService

__all__ = ["PermissionGrantService"]
