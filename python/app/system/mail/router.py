"""管理后台 - 邮箱账号、邮件模版、邮件日志，对应 Java MailAccountController、MailTemplateController、MailLogController。

精简列表另有 `simple-list` 别名，只要求登录。
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import STATUS_ENABLE, USER_TYPE_ADMIN
from app.framework.common.pojo import PageResult
from app.framework.security import AUTHENTICATED, require_permission
from app.framework.tenant import TenantScope
from app.framework.web.params import QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, login_user, operator, tenant_scope
from app.system.mail.schemas import (
    MailAccountRespVO,
    MailAccountSaveReqVO,
    MailAccountSimpleRespVO,
    MailLogRespVO,
    MailTemplateRespVO,
    MailTemplateSaveReqVO,
    MailTemplateSendReqVO,
    MailTemplateSimpleRespVO,
)
from app.system.mail.service import MailService, UserMailLookup
from app.system.user.service import AdminUserService


def register(routes: RouteGroup, service: MailService, users: AdminUserService) -> None:
    _register_account(routes, service)
    _register_template(routes, service, users)
    _register_log(routes, service)


def _register_account(routes: RouteGroup, service: MailService) -> None:
    @routes.route(
        "POST",
        "/system/mail-account/create",
        require_permission("system:mail-account:create"),
        body=MailAccountSaveReqVO,
        result=int,
    )
    async def create_mail_account(request: Request) -> Response:
        req = await bind_json(request, MailAccountSaveReqVO)
        await authorize(request)
        return success(await service.create_mail_account(operator(request), req))

    @routes.route(
        "PUT",
        "/system/mail-account/update",
        require_permission("system:mail-account:update"),
        body=MailAccountSaveReqVO,
        result=bool,
    )
    async def update_mail_account(request: Request) -> Response:
        req = await bind_json(request, MailAccountSaveReqVO)
        await authorize(request)
        await service.update_mail_account(operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/mail-account/delete",
        require_permission("system:mail-account:delete"),
        query={"id": int},
        result=bool,
    )
    async def delete_mail_account(request: Request) -> Response:
        account_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_mail_account(operator(request), account_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/mail-account/delete-list",
        require_permission("system:mail-account:delete"),
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_mail_account_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_mail_account_list(operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET",
        "/system/mail-account/get",
        require_permission("system:mail-account:query"),
        query={"id": int},
        result=MailAccountRespVO,
    )
    async def get_mail_account(request: Request) -> Response:
        account_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_mail_account(account_id)
        return success(MailAccountRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/system/mail-account/page",
        require_permission("system:mail-account:query"),
        query={"pageNo": int | None, "pageSize": int | None, "mail": str | None, "username": str | None},
        result=PageResult[MailAccountRespVO],
    )
    async def get_mail_account_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        mail, username = binder.string("mail"), binder.string("username")
        binder.check()
        await authorize(request)
        result = await service.get_mail_account_page(page, mail, username)
        return success(result.map(MailAccountRespVO.of).to_wire())

    async def simple_list(request: Request) -> Response:
        rows = await service.get_mail_account_list()
        return success([MailAccountSimpleRespVO.of(row) for row in rows])

    @routes.route("GET", "/system/mail-account/list-all-simple", AUTHENTICATED, result=list[MailAccountSimpleRespVO])
    async def get_simple_mail_account_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route("GET", "/system/mail-account/simple-list", AUTHENTICATED, result=list[MailAccountSimpleRespVO])
    async def get_simple_mail_account_list(request: Request) -> Response:
        return await simple_list(request)


def _register_template(routes: RouteGroup, service: MailService, users: AdminUserService) -> None:
    @routes.route(
        "POST",
        "/system/mail-template/create",
        require_permission("system:mail-template:create"),
        body=MailTemplateSaveReqVO,
        result=int,
    )
    async def create_mail_template(request: Request) -> Response:
        req = await bind_json(request, MailTemplateSaveReqVO)
        await authorize(request)
        return success(await service.create_mail_template(operator(request), req))

    @routes.route(
        "PUT",
        "/system/mail-template/update",
        require_permission("system:mail-template:update"),
        body=MailTemplateSaveReqVO,
        result=bool,
    )
    async def update_mail_template(request: Request) -> Response:
        req = await bind_json(request, MailTemplateSaveReqVO)
        await authorize(request)
        await service.update_mail_template(operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/mail-template/delete",
        require_permission("system:mail-template:delete"),
        query={"id": int},
        result=bool,
    )
    async def delete_mail_template(request: Request) -> Response:
        template_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_mail_template(operator(request), template_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/mail-template/delete-list",
        require_permission("system:mail-template:delete"),
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_mail_template_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_mail_template_list(operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET",
        "/system/mail-template/get",
        require_permission("system:mail-template:query"),
        query={"id": int},
        result=MailTemplateRespVO,
    )
    async def get_mail_template(request: Request) -> Response:
        template_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_mail_template(template_id)
        return success(MailTemplateRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/system/mail-template/page",
        require_permission("system:mail-template:query"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "status": int | None,
            "code": str | None,
            "name": str | None,
            "accountId": int | None,
            "createTime": list[str] | None,
        },
        result=PageResult[MailTemplateRespVO],
    )
    async def get_mail_template_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        status, code, name = binder.int32("status"), binder.string("code"), binder.string("name")
        account_id, create_time = binder.int64("accountId"), binder.time_range("createTime")
        binder.check()
        await authorize(request)
        result = await service.get_mail_template_page(
            page, status=status, code=code, name=name, account_id=account_id, create_time=create_time
        )
        return success(result.map(MailTemplateRespVO.of).to_wire())

    async def simple_list(request: Request) -> Response:
        rows = await service.get_mail_template_list_by_status(STATUS_ENABLE)
        return success([MailTemplateSimpleRespVO.of(row) for row in rows])

    @routes.route("GET", "/system/mail-template/list-all-simple", AUTHENTICATED, result=list[MailTemplateSimpleRespVO])
    async def get_simple_mail_template_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route("GET", "/system/mail-template/simple-list", AUTHENTICATED, result=list[MailTemplateSimpleRespVO])
    async def get_simple_mail_template_list(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "POST",
        "/system/mail-template/send-mail",
        require_permission("system:mail-template:send-mail"),
        body=MailTemplateSendReqVO,
        result=int,
    )
    async def send_mail(request: Request) -> Response:
        """MailTemplateController#sendMail：按当前管理员发送（getLoginUserId），管理员的邮箱按请求租户读取、不套数据
        权限。"""
        req = await bind_json(request, MailTemplateSendReqVO)
        scope = await tenant_scope(request)
        assert req.template_code is not None
        user = login_user(request)
        log_id = await service.send_single_mail(
            operator(request),
            to_mails=req.to_mails,
            cc_mails=req.cc_mails,
            bcc_mails=req.bcc_mails,
            user_id=user.id if user is not None else None,
            user_type=USER_TYPE_ADMIN,
            lookup=_admin_mail_lookup(users, scope),
            template_code=req.template_code,
            template_params=req.template_params,
        )
        return success(log_id)


def _admin_mail_lookup(users: AdminUserService, scope: TenantScope) -> UserMailLookup:
    async def lookup(user_id: int, user_type: int) -> str | None:
        if user_type != USER_TYPE_ADMIN:  # 会员不在首版范围内
            return None
        found = await users.get_user(scope, user_id)
        return None if found is None else found["email"]

    return lookup


def _register_log(routes: RouteGroup, service: MailService) -> None:
    @routes.route(
        "GET",
        "/system/mail-log/page",
        require_permission("system:mail-log:query"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "userId": int | None,
            "userType": int | None,
            "toMail": str | None,
            "accountId": int | None,
            "templateId": int | None,
            "sendStatus": int | None,
            "sendTime": list[str] | None,
        },
        result=PageResult[MailLogRespVO],
    )
    async def get_mail_log_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        user_id, user_type, to_mail = binder.int64("userId"), binder.int32("userType"), binder.string("toMail")
        account_id, template_id = binder.int64("accountId"), binder.int64("templateId")
        send_status, send_time = binder.int32("sendStatus"), binder.time_range("sendTime")
        binder.check()
        await authorize(request)
        result = await service.get_mail_log_page(
            page,
            user_id=user_id,
            user_type=user_type,
            to_mail=to_mail,
            account_id=account_id,
            template_id=template_id,
            send_status=send_status,
            send_time=send_time,
        )
        return success(result.map(MailLogRespVO.of).to_wire())

    @routes.route(
        "GET",
        "/system/mail-log/get",
        require_permission("system:mail-log:query"),
        query={"id": int},
        result=MailLogRespVO,
    )
    async def get_mail_log(request: Request) -> Response:
        log_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_mail_log(log_id)
        return success(MailLogRespVO.of(row) if row is not None else None)
