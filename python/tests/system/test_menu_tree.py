"""登录用户菜单的纯逻辑：剔除禁用菜单、按钮不进树、按 sort 稳定排序、找不到父节点的丢弃。"""

from typing import Any

from app.system.auth.service import _distinct, build_menu_tree
from app.system.permission.schemas import MenuRespVO
from app.system.permission.service import filter_disable_menus


def menu(menu_id: int, parent_id: int, sort: int = 0, menu_type: int = 2, status: int = 0) -> dict[str, Any]:
    return {
        "id": menu_id,
        "parent_id": parent_id,
        "sort": sort,
        "type": menu_type,
        "status": status,
        "name": f"m{menu_id}",
        "path": "",
        "component": None,
        "component_name": None,
        "icon": "#",
        "visible": True,
        "keep_alive": False,
        "always_show": True,
        "permission": f"p:{menu_id}",
    }


def test_filter_disable_menus_removes_disabled_subtrees() -> None:
    menus = [menu(1, 0), menu(2, 1, status=1), menu(3, 2), menu(4, 1), menu(5, 99)]
    assert [item["id"] for item in filter_disable_menus(menus)] == [1, 4]  # type: ignore[arg-type]


def test_build_menu_tree() -> None:
    menus = [menu(1, 0, sort=2), menu(2, 0, sort=1), menu(3, 1), menu(4, 1, menu_type=3), menu(5, 77)]
    tree = build_menu_tree(menus)  # type: ignore[arg-type]
    assert [node.id for node in tree] == [2, 1]
    assert tree[0].children is None
    assert tree[1].children is not None and [node.id for node in tree[1].children] == [3]
    assert build_menu_tree([]) == []


def test_null_text_columns() -> None:
    """Oracle 把空串存成 NULL：响应照 Java 的 String 输出 null，权限标识集合去掉 null。"""
    row = {**menu(1, 0), "path": None, "icon": None, "permission": None, "create_time": None}
    (node,) = build_menu_tree([row])  # type: ignore[list-item]
    assert (node.path, node.icon) == (None, None)
    assert MenuRespVO.of(row).permission is None  # type: ignore[arg-type]
    assert _distinct(["a", None, "b", "a"]) == ["a", "b"]
