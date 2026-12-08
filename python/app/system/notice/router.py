"""管理后台 - 通知公告，对应 Java NoticeController。推送（`/system/notice/push`）随 WebSocket、SSE 实现，尚未登记。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import operator, require_permission, tenant_scope
from app.system.notice.schemas import NoticeRespVO, NoticeSaveReqVO
from app.system.notice.service import NoticeService


def register(routes: RouteGroup, service: NoticeService) -> None:
    @routes.route("POST", "/system/notice/create", require_permission("system:notice:create"), summary="创建通知公告")
    async def create_notice(request: Request) -> Response:
        req = await bind_json(request, NoticeSaveReqVO)
        scope = await tenant_scope(request)
        return success(await service.create_notice(scope, operator(request), req))

    @routes.route("PUT", "/system/notice/update", require_permission("system:notice:update"), summary="修改通知公告")
    async def update_notice(request: Request) -> Response:
        req = await bind_json(request, NoticeSaveReqVO)
        scope = await tenant_scope(request)
        await service.update_notice(scope, operator(request), req)
        return success(True)

    @routes.route("DELETE", "/system/notice/delete", require_permission("system:notice:delete"), summary="删除通知公告")
    async def delete_notice(request: Request) -> Response:
        notice_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        await service.delete_notice(scope, operator(request), notice_id)
        return success(True)

    @routes.route(
        "DELETE", "/system/notice/delete-list", require_permission("system:notice:delete"), summary="批量删除通知公告"
    )
    async def delete_notice_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        scope = await tenant_scope(request)
        await service.delete_notice_list(scope, operator(request), ids.values)
        return success(True)

    @routes.route("GET", "/system/notice/page", require_permission("system:notice:query"), summary="获取通知公告列表")
    async def get_notice_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        title, status = binder.string("title"), binder.int32("status")
        binder.check()
        scope = await tenant_scope(request)
        result = await service.get_notice_page(scope, page, title, status)
        return success(result.map(NoticeRespVO.of).to_wire())

    @routes.route("GET", "/system/notice/get", require_permission("system:notice:query"), summary="获得通知公告")
    async def get_notice(request: Request) -> Response:
        notice_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_notice(scope, notice_id)
        return success(NoticeRespVO.of(row) if row is not None else None)
