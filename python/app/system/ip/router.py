"""管理后台 - 地区，对应 Java module-system 的 controller/admin/ip/AreaController（规则同 Go 参照
`internal/system/ip`）。数据来自 framework.ip；两个接口只要求登录。"""

from __future__ import annotations

from typing import Any

from starlette.requests import Request
from starlette.responses import Response

from app.framework import ip
from app.framework.web.request import Params
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import AUTHENTICATED

# IP 查到的地区编号不在 area.csv 里时的返回值
UNKNOWN_AREA = "未知"


class AreaMissingError(ValueError):
    """hutool `Assert.notNull` 的 IllegalArgumentException，按系统异常返回。"""


def _nodes(areas: list[ip.Area]) -> list[dict[str, Any]]:
    """AreaNodeRespVO（id、name、children）：叶子节点的 children 是空数组。"""
    return [{"id": area.id, "name": area.name, "children": _nodes(area.children)} for area in areas]


def register(routes: RouteGroup) -> None:
    @routes.route("GET", "/system/area/tree", AUTHENTICATED, summary="获得地区树")
    async def get_area_tree(request: Request) -> Response:
        china = ip.get_area(ip.ID_CHINA)
        if china is None:
            raise AreaMissingError("获取不到中国")
        return success(_nodes(china.children))

    @routes.route("GET", "/system/area/get-by-ip", AUTHENTICATED, summary="获得 IP 对应的地区名")
    async def get_area_by_ip(request: Request) -> Response:
        """IP 不合法时 Java 由 ip2region 抛异常，落入系统异常。"""
        params = await Params.of(request)
        name = ip.format_area(ip.get_area_id(params.required_string("ip")))
        return success(UNKNOWN_AREA if name is None else name)
