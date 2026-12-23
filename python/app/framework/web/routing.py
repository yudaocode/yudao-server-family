"""路由登记：每条路由显式标出是否免登录、是否忽略租户与权限码（`Access`），并记录忽略租户、按路径放行的路径。

GET 路由同时登记 HEAD（Spring 的 GET 映射接受 HEAD），同一处理器、同样的租户规则与权限码；但 @PermitAll 只按映射
登记的方法放行，所以 HEAD 仍要求登录，除非路径另由 SecurityConfiguration 按路径放行（`Access.path_permit_all`）。

Starlette 的 `{名字:path}` 参数对应 Spring 路径末尾的 `**`（如 `/infra/file/{configId}/get/{path:path}` 即
`/infra/file/{configId}/get/**`），忽略租户与按路径放行的规则按 Spring 写法记录。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from starlette.responses import JSONResponse, Response

from app.framework.security import Access, ant_match
from app.framework.web.openapi import (
    Schema,
    common_result,
    json_response,
    nested_models,
    query_parameters,
    request_body,
    result_schema,
    upload_body,
)
from app.framework.web.security import Guard

Endpoint = Callable[..., Awaitable[Response]]

_PATH_PARAM = re.compile(r"\{[^}:]+:path\}$")


def spring_pattern(path: str) -> str:
    """Starlette 路由路径换成 Spring 写法：结尾的 `{名字:path}` 写成 `**`。"""
    return _PATH_PARAM.sub("**", path)


class RouteGroup:
    """包装 `/admin-api` 路由组。"""

    def __init__(self, prefix: str = "/admin-api") -> None:
        self.prefix = prefix
        # 与 Spring 6 一致不匹配尾斜杠（应用级同样关闭重定向）
        self.router = APIRouter(prefix=prefix, redirect_slashes=False)
        self.models: dict[str, type[BaseModel]] = {}
        self.tenant_ignore_paths: list[str] = []
        self.permit_all_paths: list[str] = []

    def _schema(self, annotation: Any) -> Schema:
        self.models.update({model.__name__: model for model in nested_models(annotation)})
        return result_schema(annotation)

    def route(
        self,
        method: str,
        path: str,
        access: Access,
        *,
        summary: str | None = None,
        query: dict[str, Any] | None = None,
        body: type[BaseModel] | None = None,
        result: type[Any] | None = None,
        response: type[BaseModel] | None = None,
        upload: bool = False,
        raw_required: bool | None = None,
        optional_token: bool = False,
    ) -> Callable[[Endpoint], Endpoint]:
        def register(endpoint: Endpoint) -> Endpoint:
            parameters = query_parameters(query or {})
            parameters.extend(
                {"name": name, "in": "path", "required": True, "schema": {"type": "string"}}
                for name in re.findall(r"{(\w+)(?::path)?}", path)
            )
            if not access.tenant_ignore:
                parameters.append(
                    {
                        "name": "tenant-id",
                        "in": "header",
                        "required": access.permit_all,
                        "schema": {"type": "integer", "format": "int64"},
                        "description": "匿名访问必填，已登录时默认取用户租户",
                    }
                )
            extra: Schema = {"parameters": parameters}
            if not access.permit_all or optional_token:
                extra["security"] = [{"Authorization": []}]
                if optional_token:
                    extra["security"].append({})
            if body:
                extra["requestBody"] = request_body("application/json", self._schema(body))
            elif upload:
                extra["requestBody"] = upload_body("directory" in (query or {}))
            elif raw_required is not None:
                extra["requestBody"] = request_body("*/*", {"type": "string"}, raw_required)
            if result:
                extra["responses"] = common_result(self._schema(result))
            elif response:  # 不包 CommonResult 的 JSON
                extra["responses"] = json_response("返回结果", self._schema(response))
            self._add(method, path, access, endpoint, summary, extra, include_in_schema=True)
            if method == "GET":
                head = Access(
                    permit_all=access.path_permit_all,
                    tenant_ignore=access.tenant_ignore,
                    permissions=access.permissions,
                    path_permit_all=access.path_permit_all,
                )
                self._add("HEAD", path, head, endpoint, summary, {}, include_in_schema=False)
            pattern = self.prefix + spring_pattern(path)
            if access.tenant_ignore:
                self.tenant_ignore_paths.append(pattern)
            if access.path_permit_all:
                self.permit_all_paths.append(pattern)
            return endpoint

        return register

    def _add(
        self,
        method: str,
        path: str,
        access: Access,
        endpoint: Endpoint,
        summary: str | None,
        extra: Schema,
        *,
        include_in_schema: bool,
    ) -> None:
        if access.permissions:
            extra["x-permissions"] = list(access.permissions)
        if access.permit_all:
            extra["x-permit-all"] = True
        if access.tenant_ignore:
            extra["x-tenant-ignore"] = True
        self.router.add_api_route(
            path,
            endpoint,
            methods=[method],
            dependencies=[Depends(Guard(access))],
            summary=summary,
            include_in_schema=include_in_schema,
            # 处理器自己返回 Response，这里只影响接口文档：没有标 result、response 的（导出、下载、SSE）不写成 JSON
            response_class=JSONResponse if "responses" in extra else Response,
            openapi_extra=extra or None,
            name=f"{endpoint.__module__}.{endpoint.__name__}:{method}",
        )

    def is_tenant_ignore_path(self, path: str) -> bool:
        """TenantSecurityWebFilter#isIgnoreUrl：@TenantIgnore 路由的路径按 AntPathMatcher 匹配请求路径（不分方法）。"""
        return any(ant_match(pattern, path) for pattern in self.tenant_ignore_paths)

    def is_permit_all_path(self, path: str) -> bool:
        """SecurityConfiguration 按路径放行（不分方法）的路径是否匹配请求路径。"""
        return any(ant_match(pattern, path) for pattern in self.permit_all_paths)
