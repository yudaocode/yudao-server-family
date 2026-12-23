"""管理后台 - 站内信模版与我的站内信，对应 Java NotifyTemplateController、NotifyMessageController。

「我的站内信」各接口取当前登录的管理员（UserTypeEnum.ADMIN）；模板表忽略租户，接口仍按请求的租户鉴权。
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import STATUS_ENABLE, USER_TYPE_ADMIN
from app.framework.common.pojo import PageResult
from app.framework.security import AUTHENTICATED, require_permission
from app.framework.web.params import QueryBinder, default_int, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, login_user, operator, tenant_scope
from app.system.notify.schemas import (
    NotifyMessageRespVO,
    NotifyTemplateRespVO,
    NotifyTemplateSaveReqVO,
    NotifyTemplateSendReqVO,
    NotifyTemplateSimpleRespVO,
)
from app.system.notify.service import NotifyService, send_user_type


def _current_user(request: Request) -> int:
    user = login_user(request)
    if user is None:
        raise RuntimeError("我的站内信需要登录用户")
    return user.id


def register(routes: RouteGroup, service: NotifyService) -> None:
    _register_template(routes, service)
    _register_message(routes, service)


def _register_template(routes: RouteGroup, service: NotifyService) -> None:
    @routes.route(
        "POST",
        "/system/notify-template/create",
        require_permission("system:notify-template:create"),
        body=NotifyTemplateSaveReqVO,
        result=int,
    )
    async def create_notify_template(request: Request) -> Response:
        req = await bind_json(request, NotifyTemplateSaveReqVO)
        await authorize(request)
        return success(await service.create_notify_template(operator(request), req))

    @routes.route(
        "PUT",
        "/system/notify-template/update",
        require_permission("system:notify-template:update"),
        body=NotifyTemplateSaveReqVO,
        result=bool,
    )
    async def update_notify_template(request: Request) -> Response:
        req = await bind_json(request, NotifyTemplateSaveReqVO)
        await authorize(request)
        await service.update_notify_template(operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/notify-template/delete",
        require_permission("system:notify-template:delete"),
        query={"id": int},
        result=bool,
    )
    async def delete_notify_template(request: Request) -> Response:
        template_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_notify_template(operator(request), template_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/notify-template/delete-list",
        require_permission("system:notify-template:delete"),
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_notify_template_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_notify_template_list(operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET",
        "/system/notify-template/get",
        require_permission("system:notify-template:query"),
        query={"id": int},
        result=NotifyTemplateRespVO,
    )
    async def get_notify_template(request: Request) -> Response:
        template_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_notify_template(template_id)
        return success(NotifyTemplateRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/system/notify-template/page",
        require_permission("system:notify-template:query"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "code": str | None,
            "name": str | None,
            "status": int | None,
        },
        result=PageResult[NotifyTemplateRespVO],
    )
    async def get_notify_template_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        code, name, status = binder.string("code"), binder.string("name"), binder.int32("status")
        create_time = binder.time_range("createTime")
        binder.check()
        await authorize(request)
        result = await service.get_notify_template_page(page, code, name, status, create_time)
        return success(result.map(NotifyTemplateRespVO.of).to_wire())

    async def simple_list(request: Request) -> Response:
        rows = await service.get_notify_template_list_by_status(STATUS_ENABLE)
        return success([NotifyTemplateSimpleRespVO.of(row) for row in rows])

    @routes.route(
        "GET", "/system/notify-template/list-all-simple", AUTHENTICATED, result=list[NotifyTemplateSimpleRespVO]
    )
    async def get_simple_notify_template_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route("GET", "/system/notify-template/simple-list", AUTHENTICATED, result=list[NotifyTemplateSimpleRespVO])
    async def get_simple_notify_template_list(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "POST",
        "/system/notify-template/send-notify",
        require_permission("system:notify-template:send-notify"),
        body=NotifyTemplateSendReqVO,
        result=int,
    )
    async def send_notify(request: Request) -> Response:
        """NotifyTemplateController#sendNotify：模板关闭时返回 null。"""
        req = await bind_json(request, NotifyTemplateSendReqVO)
        scope = await tenant_scope(request)
        assert req.user_id is not None and req.user_type is not None and req.template_code is not None
        message_id = await service.send_single_notify(
            scope,
            operator(request),
            req.user_id,
            send_user_type(req.user_type),
            req.template_code,
            req.template_params,
        )
        return success(message_id)


def _register_message(routes: RouteGroup, service: NotifyService) -> None:
    @routes.route(
        "GET",
        "/system/notify-message/get",
        require_permission("system:notify-message:query"),
        query={"id": int},
        result=NotifyMessageRespVO,
    )
    async def get_notify_message(request: Request) -> Response:
        message_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_notify_message(scope, message_id)
        return success(NotifyMessageRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/system/notify-message/page",
        require_permission("system:notify-message:query"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "userId": int | None,
            "userType": int | None,
            "templateCode": str | None,
            "templateType": int | None,
        },
        result=PageResult[NotifyMessageRespVO],
    )
    async def get_notify_message_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        user_id, user_type = binder.int64("userId"), binder.int32("userType")
        template_code, template_type = binder.string("templateCode"), binder.int32("templateType")
        create_time = binder.time_range("createTime")
        binder.check()
        scope = await tenant_scope(request)
        result = await service.get_notify_message_page(
            scope,
            page,
            user_id=user_id,
            user_type=user_type,
            template_code=template_code,
            template_type=template_type,
            create_time=create_time,
        )
        return success(result.map(NotifyMessageRespVO.of).to_wire())

    @routes.route(
        "GET",
        "/system/notify-message/my-page",
        AUTHENTICATED,
        query={"pageNo": int | None, "pageSize": int | None, "readStatus": bool | None, "createTime": list[str] | None},
        result=PageResult[NotifyMessageRespVO],
    )
    async def get_my_notify_message_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        read_status, create_time = binder.boolean("readStatus"), binder.time_range("createTime")
        binder.check()
        scope = await tenant_scope(request)
        result = await service.get_my_notify_message_page(
            scope,
            page,
            read_status=read_status,
            create_time=create_time,
            user_id=_current_user(request),
            user_type=USER_TYPE_ADMIN,
        )
        return success(result.map(NotifyMessageRespVO.of).to_wire())

    @routes.route("PUT", "/system/notify-message/update-read", AUTHENTICATED, query={"ids": list[int]}, result=bool)
    async def update_notify_message_read(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        scope = await tenant_scope(request)
        await service.update_notify_message_read(
            scope, operator(request), ids.values, ids.empty, _current_user(request), USER_TYPE_ADMIN
        )
        return success(True)

    @routes.route("PUT", "/system/notify-message/update-all-read", AUTHENTICATED, result=bool)
    async def update_all_notify_message_read(request: Request) -> Response:
        scope = await tenant_scope(request)
        await service.update_all_notify_message_read(scope, operator(request), _current_user(request), USER_TYPE_ADMIN)
        return success(True)

    @routes.route(
        "GET",
        "/system/notify-message/get-unread-list",
        AUTHENTICATED,
        query={"size": int | None},
        result=list[NotifyMessageRespVO],
    )
    async def get_unread_notify_message_list(request: Request) -> Response:
        """`@RequestParam(name = "size", defaultValue = "10") Integer size`。"""
        size = default_int(await Params.of(request), "size", 10)
        scope = await tenant_scope(request)
        rows = await service.get_unread_notify_message_list(scope, _current_user(request), USER_TYPE_ADMIN, size)
        return success([NotifyMessageRespVO.of(row) for row in rows])

    @routes.route("GET", "/system/notify-message/get-unread-count", AUTHENTICATED, result=int)
    async def get_unread_notify_message_count(request: Request) -> Response:
        scope = await tenant_scope(request)
        return success(await service.get_unread_notify_message_count(scope, _current_user(request), USER_TYPE_ADMIN))
