"""管理后台 - 社交客户端（SocialClientController）、社交用户（SocialUserController），规则同 Go 参照
`internal/system/social/handler.go`。小程序订阅消息测试 `send-subscribe-message` 不在首版范围。
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import USER_TYPE_ADMIN
from app.framework.common.pojo import PageResult
from app.framework.security import AUTHENTICATED, LoginUser, require_permission
from app.framework.tenant import TenantScope
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import login_user, operator, tenant_scope
from app.system.social.schemas import (
    SocialClientRespVO,
    SocialClientSaveReqVO,
    SocialUserBindReqVO,
    SocialUserRespVO,
    SocialUserUnbindReqVO,
)
from app.system.social.service import BindPurpose, SocialService

USER_QUERY = require_permission("system:social-user:query")
CLIENT_CREATE = require_permission("system:social-client:create")
CLIENT_UPDATE = require_permission("system:social-client:update")
CLIENT_DELETE = require_permission("system:social-client:delete")
CLIENT_QUERY = require_permission("system:social-client:query")


async def _own_tenant(request: Request) -> tuple[TenantScope, LoginUser]:
    """本人的绑定、解绑与绑定列表按登录用户自己的租户读写，不随 visit-tenant-id 切换（Java 这三个接口不在
    ignore-visit-urls 里，访问其它租户时会在目标租户写入或清理本人编号的绑定）。"""
    scope = await tenant_scope(request)
    user = login_user(request)
    if user is None:
        raise RuntimeError("登录用户不能为空")
    if scope.is_ignore:
        return scope, user
    return TenantScope.of(user.tenant_id), user


def register(routes: RouteGroup, service: SocialService) -> None:
    _register_user(routes, service)
    _register_client(routes, service)


def _register_user(routes: RouteGroup, service: SocialService) -> None:
    @routes.route(
        "POST",
        "/system/social-user/bind",
        AUTHENTICATED,
        summary="社交绑定，使用 code 授权码",
        body=SocialUserBindReqVO,
        result=bool,
    )
    async def social_bind(request: Request) -> Response:
        req = await bind_json(request, SocialUserBindReqVO)
        scope, user = await _own_tenant(request)
        assert req.type is not None and req.code is not None and req.state is not None
        await service.bind_social_user(
            scope, user.id, USER_TYPE_ADMIN, req.type, req.code, req.state, operator(request), BindPurpose.PROFILE
        )
        return success(True)

    @routes.route(
        "DELETE",
        "/system/social-user/unbind",
        AUTHENTICATED,
        summary="取消社交绑定",
        body=SocialUserUnbindReqVO,
        result=bool,
    )
    async def social_unbind(request: Request) -> Response:
        req = await bind_json(request, SocialUserUnbindReqVO)
        scope, user = await _own_tenant(request)
        await service.unbind_social_user(scope, user.id, USER_TYPE_ADMIN, req.type, req.openid)
        return success(True)

    @routes.route(
        "GET",
        "/system/social-user/get-bind-list",
        AUTHENTICATED,
        summary="获得绑定社交用户列表",
        result=list[SocialUserRespVO],
    )
    async def get_bind_list(request: Request) -> Response:
        scope, user = await _own_tenant(request)
        rows = await service.get_social_user_list(scope, user.id, USER_TYPE_ADMIN)
        return success([SocialUserRespVO.brief(row) for row in rows])

    @routes.route(
        "GET", "/system/social-user/get", USER_QUERY, summary="获得社交用户", query={"id": int}, result=SocialUserRespVO
    )
    async def get_social_user(request: Request) -> Response:
        social_user_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_social_user(scope, social_user_id)
        return success(SocialUserRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/system/social-user/page",
        USER_QUERY,
        summary="获得社交用户分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "type": int | None,
            "nickname": str | None,
            "openid": str | None,
        },
        result=PageResult[SocialUserRespVO],
    )
    async def get_social_user_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        social_type, nickname, openid = binder.int32("type"), binder.string("nickname"), binder.string("openid")
        create_time = binder.time_range("createTime")
        binder.check()
        scope = await tenant_scope(request)
        result = await service.get_social_user_page(scope, page, social_type, nickname, openid, create_time)
        return success(result.map(SocialUserRespVO.of).to_wire())


def _register_client(routes: RouteGroup, service: SocialService) -> None:
    @routes.route(
        "POST",
        "/system/social-client/create",
        CLIENT_CREATE,
        summary="创建社交客户端",
        body=SocialClientSaveReqVO,
        result=int,
    )
    async def create_social_client(request: Request) -> Response:
        req = await bind_json(request, SocialClientSaveReqVO)
        scope = await tenant_scope(request)
        return success(await service.create_social_client(scope, operator(request), req))

    @routes.route(
        "PUT",
        "/system/social-client/update",
        CLIENT_UPDATE,
        summary="更新社交客户端",
        body=SocialClientSaveReqVO,
        result=bool,
    )
    async def update_social_client(request: Request) -> Response:
        req = await bind_json(request, SocialClientSaveReqVO)
        scope = await tenant_scope(request)
        await service.update_social_client(scope, operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/social-client/delete",
        CLIENT_DELETE,
        summary="删除社交客户端",
        query={"id": int},
        result=bool,
    )
    async def delete_social_client(request: Request) -> Response:
        client_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        await service.delete_social_client(scope, operator(request), client_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/social-client/delete-list",
        CLIENT_DELETE,
        summary="批量删除社交客户端",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_social_client_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        scope = await tenant_scope(request)
        await service.delete_social_client_list(scope, operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET",
        "/system/social-client/get",
        CLIENT_QUERY,
        summary="获得社交客户端",
        query={"id": int},
        result=SocialClientRespVO,
    )
    async def get_social_client(request: Request) -> Response:
        client_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_social_client(scope, client_id)
        return success(SocialClientRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/system/social-client/page",
        CLIENT_QUERY,
        summary="获得社交客户端分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "name": str | None,
            "socialType": int | None,
            "userType": int | None,
            "clientId": str | None,
            "status": int | None,
        },
        result=PageResult[SocialClientRespVO],
    )
    async def get_social_client_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        filters = {
            "name": binder.string("name"),
            "social_type": binder.int32("socialType"),
            "user_type": binder.int32("userType"),
            "client_id": binder.string("clientId"),
            "status": binder.int32("status"),
        }
        binder.check()
        scope = await tenant_scope(request)
        result = await service.get_social_client_page(scope, page, filters)
        return success(result.map(SocialClientRespVO.of).to_wire())
