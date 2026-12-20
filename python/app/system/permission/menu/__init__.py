"""菜单，对应 Java MenuServiceImpl，见同包 service。"""

from app.system.permission.menu.service import MenuService, NullMenuIdError

__all__ = ["MenuService", "NullMenuIdError"]
