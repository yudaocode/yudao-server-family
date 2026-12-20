"""地区树（Java yudao-spring-boot-starter-biz-ip 的 AreaUtils，规则同 Go 参照 `framework/ip`）。

area.csv 原样取自 Java 基线 9be291b8 的 resources，第一次使用时加载（见同目录 NOTICE）。
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from pathlib import Path

# 全球（Area.ID_GLOBAL）与中国（Area.ID_CHINA）
ID_GLOBAL = 0
ID_CHINA = 1
# AreaTypeEnum 的取值个数（国家、省份、城市、地区），format 用它防止死循环
_AREA_TYPE_COUNT = 4

_DIR = Path(__file__).parent


@dataclass(eq=False)
class Area:
    """一个地区节点。children 按 area.csv 的行序。"""

    id: int
    name: str
    type: int | None = None
    parent: Area | None = None
    children: list[Area] = field(default_factory=list)


@functools.cache
def _areas() -> dict[int, Area]:
    areas: dict[int, Area] = {ID_GLOBAL: Area(ID_GLOBAL, "全球")}
    links: list[tuple[int, int]] = []
    lines = (_DIR / "area.csv").read_text(encoding="utf-8").split("\n")
    for line in lines[1:]:  # 第一行是表头
        line = line.removesuffix("\r")
        if not line:
            continue
        fields = line.split(",")
        area_id, area_type, parent_id = int(fields[0]), int(fields[2]), int(fields[3])
        areas[area_id] = Area(area_id, fields[1], area_type)
        links.append((area_id, parent_id))
    # 第二遍按行序建立父子关系（Area 没有 parentId 字段）
    for area_id, parent_id in links:
        area, parent = areas[area_id], areas.get(parent_id)
        if parent is None or parent is area:
            raise ValueError(f"area.csv：{area_id} 的父节点 {parent_id} 不合法")
        area.parent = parent
        parent.children.append(area)
    return areas


def get_area(area_id: int) -> Area | None:
    """AreaUtils#getArea：不存在为 None。"""
    return _areas().get(area_id)


def format_area(area_id: int) -> str | None:
    """AreaUtils#format(id)：自下而上用空格连接名称，父节点是全球或中国时停止，最多 4 级；地区不存在时为 None。"""
    area = get_area(area_id)
    if area is None:
        return None
    names: list[str] = []
    for _ in range(_AREA_TYPE_COUNT):
        names.insert(0, area.name)
        parent = area.parent
        if parent is None or parent.id in (ID_GLOBAL, ID_CHINA):
            break
        area = parent
    return " ".join(names)
