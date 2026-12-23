"""管理后台 - 通知公告，对应 Java NoticeController。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import RowMapping
from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import USER_TYPE_ADMIN
from app.framework.common.exception import BAD_REQUEST, ServiceException
from app.framework.common.pojo import PageResult
from app.framework.security import require_permission
from app.framework.sse.sender import SseSender
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import operator, tenant_scope
from app.framework.websocket.sender import WebSocketSender
from app.system.notice.schemas import NoticeRespVO, NoticeSaveReqVO
from app.system.notice.service import NoticeService

# 推送方式（NoticeController.TRANSPORT_WEBSOCKET、TRANSPORT_SSE），区分大小写
TRANSPORT_WEBSOCKET = "WEBSOCKET"
TRANSPORT_SSE = "SSE"
TRANSPORT_INVALID = "推送方式必须是 WEBSOCKET 或 SSE"
NOTICE_PUSH = "notice-push"


class NoticeNullError(ValueError):
    """hutool `Assert.notNull` 抛出的 IllegalArgumentException，按系统异常返回。"""


def push_content(row: RowMapping) -> dict[str, Any]:
    """推送的公告：NoticeDO 经 Spring ObjectMapper 序列化，Jackson 先输出父类 BaseDO 的字段（属性顺序同 Go 参照
    noticePushContent）。查到的行都未删除，deleted 恒为 false。"""
    return {
        "createTime": row["create_time"],
        "updateTime": row["update_time"],
        "creator": row["creator"],
        "updater": row["updater"],
        "deleted": False,
        "id": row["id"],
        "title": row["title"],
        "type": row["type"],
        "content": row["content"],
        "status": row["status"],
    }


def register(routes: RouteGroup, service: NoticeService, websocket: WebSocketSender, sse: SseSender | None) -> None:
    """sse 为 None 表示 SSE 关闭（yudao.sse.enable=false）：经 SSE 推送时不发送，仍返回成功。"""

    @routes.route(
        "POST",
        "/system/notice/push",
        require_permission("system:notice:update"),
        summary="推送通知公告",
        query={"id": int, "transport": str | None},
        result=bool,
    )
    async def push(request: Request) -> Response:
        """NoticeController#push：按 transport 经 WebSocket 或 SSE 发给当前租户全部在线的管理员。先查公告（不存在按
        系统异常），再判断推送方式；没有事务，查到即同步发送。"""
        params = await Params.of(request)
        notice_id = required_long(params, "id")
        # @RequestParam(defaultValue = "WEBSOCKET")：缺参或空串取默认值；多个值按逗号连接
        transport = params.string("transport") or TRANSPORT_WEBSOCKET
        scope = await tenant_scope(request)
        row = await service.get_notice(scope, notice_id)
        if row is None:
            raise NoticeNullError("公告不能为空")
        # 发送时的租户即请求的租户（TenantContextHolder）
        if transport == TRANSPORT_SSE:
            if sse is not None:
                await sse.send_object_to_user_type(scope.tenant_id, USER_TYPE_ADMIN, NOTICE_PUSH, push_content(row))
        elif transport == TRANSPORT_WEBSOCKET:
            await websocket.send_object_to_user_type(scope.tenant_id, USER_TYPE_ADMIN, NOTICE_PUSH, push_content(row))
        else:
            raise ServiceException(BAD_REQUEST.code, TRANSPORT_INVALID)
        return success(True)

    @routes.route(
        "POST",
        "/system/notice/create",
        require_permission("system:notice:create"),
        summary="创建通知公告",
        body=NoticeSaveReqVO,
        result=int,
    )
    async def create_notice(request: Request) -> Response:
        req = await bind_json(request, NoticeSaveReqVO)
        scope = await tenant_scope(request)
        return success(await service.create_notice(scope, operator(request), req))

    @routes.route(
        "PUT",
        "/system/notice/update",
        require_permission("system:notice:update"),
        summary="修改通知公告",
        body=NoticeSaveReqVO,
        result=bool,
    )
    async def update_notice(request: Request) -> Response:
        req = await bind_json(request, NoticeSaveReqVO)
        scope = await tenant_scope(request)
        await service.update_notice(scope, operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/notice/delete",
        require_permission("system:notice:delete"),
        summary="删除通知公告",
        query={"id": int},
        result=bool,
    )
    async def delete_notice(request: Request) -> Response:
        notice_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        await service.delete_notice(scope, operator(request), notice_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/notice/delete-list",
        require_permission("system:notice:delete"),
        summary="批量删除通知公告",
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_notice_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        scope = await tenant_scope(request)
        await service.delete_notice_list(scope, operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET",
        "/system/notice/page",
        require_permission("system:notice:query"),
        summary="获取通知公告列表",
        query={"pageNo": int | None, "pageSize": int | None, "title": str | None, "status": int | None},
        result=PageResult[NoticeRespVO],
    )
    async def get_notice_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        title, status = binder.string("title"), binder.int32("status")
        binder.check()
        scope = await tenant_scope(request)
        result = await service.get_notice_page(scope, page, title, status)
        return success(result.map(NoticeRespVO.of).to_wire())

    @routes.route(
        "GET",
        "/system/notice/get",
        require_permission("system:notice:query"),
        summary="获得通知公告",
        query={"id": int},
        result=NoticeRespVO,
    )
    async def get_notice(request: Request) -> Response:
        notice_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_notice(scope, notice_id)
        return success(NoticeRespVO.of(row) if row is not None else None)
