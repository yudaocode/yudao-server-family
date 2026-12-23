"""管理后台 - OAuth2 客户端，对应 Java OAuth2ClientController（规则同 Go 参照 `internal/system/oauth2/client`）。

客户端表是 @TenantIgnore 的实体，但控制器没有 @TenantIgnore：接口照常要求租户与登录。
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.pojo import PageResult
from app.framework.security import require_permission
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, operator
from app.system.oauth2.client_service import OAuth2ClientService
from app.system.oauth2.schemas import OAuth2ClientRespVO, OAuth2ClientSaveReqVO

_PREFIX = "/system/oauth2-client"
CREATE = require_permission("system:oauth2-client:create")
UPDATE = require_permission("system:oauth2-client:update")
DELETE = require_permission("system:oauth2-client:delete")
QUERY = require_permission("system:oauth2-client:query")


def register(routes: RouteGroup, service: OAuth2ClientService) -> None:
    @routes.route(
        "POST", _PREFIX + "/create", CREATE, summary="创建 OAuth2 客户端", body=OAuth2ClientSaveReqVO, result=int
    )
    async def create_oauth2_client(request: Request) -> Response:
        req = await bind_json(request, OAuth2ClientSaveReqVO)
        await authorize(request)
        return success(await service.create_oauth2_client(operator(request), req))

    @routes.route(
        "PUT", _PREFIX + "/update", UPDATE, summary="更新 OAuth2 客户端", body=OAuth2ClientSaveReqVO, result=bool
    )
    async def update_oauth2_client(request: Request) -> Response:
        req = await bind_json(request, OAuth2ClientSaveReqVO)
        await authorize(request)
        await service.update_oauth2_client(operator(request), req)
        return success(True)

    @routes.route("DELETE", _PREFIX + "/delete", DELETE, summary="删除 OAuth2 客户端", query={"id": int}, result=bool)
    async def delete_oauth2_client(request: Request) -> Response:
        client_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_oauth2_client(operator(request), client_id)
        return success(True)

    @routes.route(
        "DELETE",
        _PREFIX + "/delete-list",
        DELETE,
        summary="批量删除 OAuth2 客户端",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_oauth2_client_list(request: Request) -> Response:
        """null 成员匹配不到行。"""
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_oauth2_client_list(operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET", _PREFIX + "/get", QUERY, summary="获得 OAuth2 客户端", query={"id": int}, result=OAuth2ClientRespVO
    )
    async def get_oauth2_client(request: Request) -> Response:
        client_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_oauth2_client(client_id)
        return success(OAuth2ClientRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        _PREFIX + "/page",
        QUERY,
        summary="获得 OAuth2 客户端分页",
        query={"pageNo": int | None, "pageSize": int | None, "name": str | None, "status": int | None},
        result=PageResult[OAuth2ClientRespVO],
    )
    async def get_oauth2_client_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        name, status = binder.string("name"), binder.int32("status")
        binder.check()
        await authorize(request)
        result = await service.get_oauth2_client_page(page, name, status)
        return success(result.map(OAuth2ClientRespVO.of).to_wire())
