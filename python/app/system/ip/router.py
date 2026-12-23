"""地区，对应 Java module-system 的 controller/admin/ip/AreaController 与 controller/app/ip/AppAreaController（规则同
Go 参照 `internal/system/ip`）。数据来自 framework.ip；管理端两个接口只要求登录，App 端地区树免登录。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework import ip
from app.framework.security import AUTHENTICATED, PERMIT_ALL
from app.framework.web.request import Params
from app.framework.web.result import RespModel, success
from app.framework.web.routing import RouteGroup

# IP 查到的地区编号不在 area.csv 里时的返回值
UNKNOWN_AREA = "未知"


class AreaMissingError(ValueError):
    """hutool `Assert.notNull` 的 IllegalArgumentException，按系统异常返回。"""


class AreaNodeRespVO(RespModel):
    """叶子节点的 children 是空数组。"""

    id: int
    name: str
    children: list[AreaNodeRespVO]


def _nodes(areas: list[ip.Area]) -> list[AreaNodeRespVO]:
    return [AreaNodeRespVO(id=area.id, name=area.name, children=_nodes(area.children)) for area in areas]


def _china_tree() -> Response:
    china = ip.get_area(ip.ID_CHINA)
    if china is None:
        raise AreaMissingError("获取不到中国")
    return success(_nodes(china.children))


def register_app(routes: RouteGroup) -> None:
    """用户 App - 地区（AppAreaController）：地区树 @PermitAll，不忽略租户（未传租户编号时 400）；AppAreaNodeRespVO
    与管理端的字段相同。"""

    @routes.route("GET", "/system/area/tree", PERMIT_ALL, summary="获得地区树", result=list[AreaNodeRespVO])
    async def get_app_area_tree(request: Request) -> Response:
        return _china_tree()


def register(routes: RouteGroup) -> None:
    @routes.route("GET", "/system/area/tree", AUTHENTICATED, summary="获得地区树", result=list[AreaNodeRespVO])
    async def get_area_tree(request: Request) -> Response:
        return _china_tree()

    @routes.route(
        "GET", "/system/area/get-by-ip", AUTHENTICATED, summary="获得 IP 对应的地区名", query={"ip": str}, result=str
    )
    async def get_area_by_ip(request: Request) -> Response:
        """IP 不合法时 Java 由 ip2region 抛异常，落入系统异常。"""
        params = await Params.of(request)
        name = ip.format_area(ip.get_area_id(params.required_string("ip")))
        return success(UNKNOWN_AREA if name is None else name)
