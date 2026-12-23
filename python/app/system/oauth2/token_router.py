"""管理后台 - OAuth2.0 令牌，对应 Java OAuth2TokenController（规则同 Go 参照 `internal/system/auth/oauth2_token.go`）。

删除照 Java 走 AdminAuthService#logout，登出日志类型为 LOGOUT_DELETE（202）；只删除属于请求租户的令牌。
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.pojo import PageResult
from app.framework.security import require_permission
from app.framework.web.params import QueryBinder
from app.framework.web.request import Params
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import tenant_scope
from app.system.auth.router import client_of
from app.system.auth.service import AdminAuthService
from app.system.enums import LOGIN_LOG_TYPE_LOGOUT_DELETE
from app.system.oauth2.schemas import OAuth2AccessTokenRespVO
from app.system.oauth2.token_repository import AccessTokenPageFilter
from app.system.oauth2.token_service import OAuth2TokenService

_PREFIX = "/system/oauth2-token"
DELETE = require_permission("system:oauth2-token:delete")


def register(routes: RouteGroup, tokens: OAuth2TokenService, auth: AdminAuthService) -> None:
    @routes.route(
        "GET",
        _PREFIX + "/page",
        require_permission("system:oauth2-token:page"),
        summary="获得访问令牌分页",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "userId": int | None,
            "userType": int | None,
            "clientId": str | None,
        },
        result=PageResult[OAuth2AccessTokenRespVO],
    )
    async def get_access_token_page(request: Request) -> Response:
        """只返回有效期内的。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        filters = AccessTokenPageFilter(
            user_id=binder.int64("userId"), user_type=binder.int32("userType"), client_id=binder.string("clientId")
        )
        binder.check()
        scope = await tenant_scope(request)
        result = await tokens.get_access_token_page(scope, page, filters)
        return success(result.map(OAuth2AccessTokenRespVO.of).to_wire())

    @routes.route(
        "DELETE", _PREFIX + "/delete", DELETE, summary="删除访问令牌", query={"accessToken": str}, result=bool
    )
    async def delete_access_token(request: Request) -> Response:
        """令牌不存在（或不属于请求租户）时照常成功。"""
        access_token = (await Params.of(request)).required_string("accessToken")
        await _logout(request, [access_token])
        return success(True)

    @routes.route(
        "DELETE",
        _PREFIX + "/delete-list",
        DELETE,
        summary="批量删除访问令牌",
        query={"accessTokens": list[str]},
        result=bool,
    )
    async def delete_access_token_list(request: Request) -> Response:
        """逐个登出；没有事务，前面的删除不因后面的失败回滚（同 Java）。"""
        access_tokens = (await Params.of(request)).required_string_list("accessTokens")
        await _logout(request, access_tokens)
        return success(True)

    async def _logout(request: Request, access_tokens: list[str]) -> None:
        scope = await tenant_scope(request)
        client = client_of(request)
        for access_token in access_tokens:
            await auth.logout(scope, client, access_token, LOGIN_LOG_TYPE_LOGOUT_DELETE)
