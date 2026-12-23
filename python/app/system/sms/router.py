"""管理后台 - 短信渠道、短信模板、短信日志与渠道回调，对应 Java SmsChannelController、SmsTemplateController、
SmsLogController、SmsCallbackController。

精简列表另有 `simple-list` 别名，只要求登录。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import STATUS_ENABLE
from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageResult
from app.framework.dict import DictApi, Dicts
from app.framework.excel import EMPTY, Sheet, date_time, dict_cell, export_page, long, text, write
from app.framework.security import AUTHENTICATED, PERMIT_ALL_TENANT_IGNORE, require_permission
from app.framework.tenant import TenantScope
from app.framework.web.params import FORMAT_FIRST, QueryBinder, required_long, required_long_list
from app.framework.web.request import Params, bind_json, form_post_body, read_body
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, operator, tenant_scope
from app.system.enums import (
    CHANNEL_ALIYUN,
    CHANNEL_HUAWEI,
    CHANNEL_QINIU,
    CHANNEL_TENCENT,
    DICT_TYPE_COMMON_STATUS,
    DICT_TYPE_SMS_CHANNEL_CODE,
    DICT_TYPE_SMS_RECEIVE_STATUS,
    DICT_TYPE_SMS_SEND_STATUS,
    DICT_TYPE_SMS_TEMPLATE_TYPE,
    DICT_TYPE_USER_TYPE,
)
from app.system.sms.schemas import (
    SmsChannelRespVO,
    SmsChannelSaveReqVO,
    SmsChannelSimpleRespVO,
    SmsLogRespVO,
    SmsTemplateRespVO,
    SmsTemplateSaveReqVO,
    SmsTemplateSendReqVO,
    SmsTemplateSimpleRespVO,
)
from app.system.sms.service import SmsService, UserMobileLookup
from app.system.user.service import AdminUserService

# 回调请求体的上限
CALLBACK_BODY_LIMIT = 2 * 1024 * 1024
_BODY_MISSING = "请求参数类型错误: request body 缺失"


_SMS_LOG_HEADERS = (
    "编号",
    "短信渠道编号",
    "短信渠道编码",
    "模板编号",
    "模板编码",
    "短信类型",
    "短信内容",
    "短信参数",
    "短信 API 的模板编号",
    "手机号",
    "用户编号",
    "用户类型",
    "发送状态",
    "发送时间",
    "短信 API 发送结果的编码",
    "短信 API 发送失败的提示",
    "短信 API 发送返回的唯一请求 ID",
    "短信 API 发送返回的序号",
    "接收状态",
    "接收时间",
    "API 接收结果的编码",
    "API 接收结果的说明",
    "创建时间",
)


def register(routes: RouteGroup, service: SmsService, users: AdminUserService, dicts: DictApi) -> None:
    _register_channel(routes, service)
    _register_template(routes, service, users, dicts)
    _register_log(routes, service, dicts)
    _register_callback(routes, service)


def _register_channel(routes: RouteGroup, service: SmsService) -> None:
    @routes.route(
        "POST",
        "/system/sms-channel/create",
        require_permission("system:sms-channel:create"),
        body=SmsChannelSaveReqVO,
        result=int,
    )
    async def create_sms_channel(request: Request) -> Response:
        req = await bind_json(request, SmsChannelSaveReqVO)
        await authorize(request)
        return success(await service.create_sms_channel(operator(request), req))

    @routes.route(
        "PUT",
        "/system/sms-channel/update",
        require_permission("system:sms-channel:update"),
        body=SmsChannelSaveReqVO,
        result=bool,
    )
    async def update_sms_channel(request: Request) -> Response:
        req = await bind_json(request, SmsChannelSaveReqVO)
        await authorize(request)
        await service.update_sms_channel(operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/sms-channel/delete",
        require_permission("system:sms-channel:delete"),
        query={"id": int},
        result=bool,
    )
    async def delete_sms_channel(request: Request) -> Response:
        channel_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_sms_channel(operator(request), channel_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/sms-channel/delete-list",
        require_permission("system:sms-channel:delete"),
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_sms_channel_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_sms_channel_list(operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET",
        "/system/sms-channel/get",
        require_permission("system:sms-channel:query"),
        query={"id": int},
        result=SmsChannelRespVO,
    )
    async def get_sms_channel(request: Request) -> Response:
        channel_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_sms_channel(channel_id)
        return success(SmsChannelRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/system/sms-channel/page",
        require_permission("system:sms-channel:query"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "status": int | None,
            "signature": str | None,
        },
        result=PageResult[SmsChannelRespVO],
    )
    async def get_sms_channel_page(request: Request) -> Response:
        binder = await QueryBinder.of(request)
        page = binder.page()
        status, signature = binder.int32("status"), binder.string("signature")
        create_time = binder.time_range("createTime", FORMAT_FIRST)
        binder.check()
        await authorize(request)
        result = await service.get_sms_channel_page(page, signature=signature, status=status, create_time=create_time)
        return success(result.map(SmsChannelRespVO.of).to_wire())

    async def simple_list(request: Request) -> Response:
        rows = await service.get_sms_channel_list()
        return success([SmsChannelSimpleRespVO.of(row) for row in rows])

    @routes.route("GET", "/system/sms-channel/list-all-simple", AUTHENTICATED, result=list[SmsChannelSimpleRespVO])
    async def get_simple_sms_channel_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route("GET", "/system/sms-channel/simple-list", AUTHENTICATED, result=list[SmsChannelSimpleRespVO])
    async def get_simple_sms_channel_list(request: Request) -> Response:
        return await simple_list(request)


def _register_template(routes: RouteGroup, service: SmsService, users: AdminUserService, dicts: DictApi) -> None:
    @routes.route(
        "POST",
        "/system/sms-template/create",
        require_permission("system:sms-template:create"),
        body=SmsTemplateSaveReqVO,
        result=int,
    )
    async def create_sms_template(request: Request) -> Response:
        req = await bind_json(request, SmsTemplateSaveReqVO)
        await authorize(request)
        return success(await service.create_sms_template(operator(request), req))

    @routes.route(
        "PUT",
        "/system/sms-template/update",
        require_permission("system:sms-template:update"),
        body=SmsTemplateSaveReqVO,
        result=bool,
    )
    async def update_sms_template(request: Request) -> Response:
        req = await bind_json(request, SmsTemplateSaveReqVO)
        await authorize(request)
        await service.update_sms_template(operator(request), req)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/sms-template/delete",
        require_permission("system:sms-template:delete"),
        query={"id": int},
        result=bool,
    )
    async def delete_sms_template(request: Request) -> Response:
        template_id = required_long(await Params.of(request), "id")
        await authorize(request)
        await service.delete_sms_template(operator(request), template_id)
        return success(True)

    @routes.route(
        "DELETE",
        "/system/sms-template/delete-list",
        require_permission("system:sms-template:delete"),
        query={"ids": list[int]},
        result=bool,
    )
    async def delete_sms_template_list(request: Request) -> Response:
        ids = required_long_list(await Params.of(request), "ids")
        await authorize(request)
        await service.delete_sms_template_list(operator(request), ids.values)
        return success(True)

    @routes.route(
        "GET",
        "/system/sms-template/get",
        require_permission("system:sms-template:query"),
        query={"id": int},
        result=SmsTemplateRespVO,
    )
    async def get_sms_template(request: Request) -> Response:
        template_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_sms_template(template_id)
        return success(SmsTemplateRespVO.of(row) if row is not None else None)

    async def template_page(request: Request, export: bool) -> PageResult[SmsTemplateRespVO]:
        """@Valid SmsTemplatePageReqVO，再判定权限；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        template_type, status, code = binder.int32("type"), binder.int32("status"), binder.string("code")
        content, api_template_id = binder.string("content"), binder.string("apiTemplateId")
        channel_id, create_time = binder.int64("channelId"), binder.time_range("createTime", FORMAT_FIRST)
        binder.check()
        await authorize(request)
        result = await service.get_sms_template_page(
            export_page(page) if export else page,
            template_type=template_type,
            status=status,
            code=code,
            content=content,
            api_template_id=api_template_id,
            channel_id=channel_id,
            create_time=create_time,
        )
        return result.map(SmsTemplateRespVO.of)

    @routes.route(
        "GET",
        "/system/sms-template/page",
        require_permission("system:sms-template:query"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "type": int | None,
            "status": int | None,
            "code": str | None,
            "content": str | None,
            "apiTemplateId": str | None,
            "channelId": int | None,
            "createTime": list[str] | None,
        },
        result=PageResult[SmsTemplateRespVO],
    )
    async def get_sms_template_page(request: Request) -> Response:
        return success((await template_page(request, False)).to_wire())

    @routes.route(
        "GET",
        "/system/sms-template/export-excel",
        require_permission("system:sms-template:export"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "type": int | None,
            "status": int | None,
            "code": str | None,
            "content": str | None,
            "apiTemplateId": str | None,
            "channelId": int | None,
            "createTime": list[str] | None,
        },
    )
    async def export_sms_template_excel(request: Request) -> Response:
        """SmsTemplateController#exportSmsTemplateExcel：短信模板.xls，工作表「数据」。"""
        result = await template_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet(
            "数据",
            "编号",
            "短信签名",
            "开启状态",
            "模板编码",
            "模板名称",
            "模板内容",
            "备注",
            "短信 API 的模板编号",
            "短信渠道编号",
            "短信渠道编码",
            "创建时间",
        )
        for row in result.items:
            sheet.add(
                long(row.id),
                await dict_cell(lookup, DICT_TYPE_SMS_TEMPLATE_TYPE, row.type),
                await dict_cell(lookup, DICT_TYPE_COMMON_STATUS, row.status),
                text(row.code),
                text(row.name),
                text(row.content),
                text(row.remark),
                text(row.api_template_id),
                long(row.channel_id),
                await dict_cell(lookup, DICT_TYPE_SMS_CHANNEL_CODE, row.channel_code),
                date_time(row.create_time),
            )
        return await write("短信模板.xls", sheet)

    async def simple_list(request: Request) -> Response:
        rows = await service.get_sms_template_list_by_status(STATUS_ENABLE)
        return success([SmsTemplateSimpleRespVO.of(row) for row in rows])

    @routes.route("GET", "/system/sms-template/list-all-simple", AUTHENTICATED, result=list[SmsTemplateSimpleRespVO])
    async def get_simple_sms_template_list_all(request: Request) -> Response:
        return await simple_list(request)

    @routes.route("GET", "/system/sms-template/simple-list", AUTHENTICATED, result=list[SmsTemplateSimpleRespVO])
    async def get_simple_sms_template_list(request: Request) -> Response:
        return await simple_list(request)

    @routes.route(
        "POST",
        "/system/sms-template/send-sms",
        require_permission("system:sms-template:send-sms"),
        body=SmsTemplateSendReqVO,
        result=int,
    )
    async def send_sms(request: Request) -> Response:
        """SmsTemplateController#sendSms：按管理员发送，userId 为 null（手机号为空时不按用户补取）。"""
        req = await bind_json(request, SmsTemplateSendReqVO)
        scope = await tenant_scope(request)
        assert req.mobile is not None and req.template_code is not None
        log_id = await service.send_single_sms_to_admin(
            operator(request),
            mobile=req.mobile,
            user_id=None,
            lookup=_admin_mobile_lookup(users, scope),
            template_code=req.template_code,
            template_params=req.template_params,
        )
        return success(log_id)


def _admin_mobile_lookup(users: AdminUserService, scope: TenantScope) -> UserMobileLookup:
    async def lookup(user_id: int) -> str | None:
        found = await users.get_user(scope, user_id)
        return None if found is None else found["mobile"]

    return lookup


def _register_log(routes: RouteGroup, service: SmsService, dicts: DictApi) -> None:
    async def log_page(request: Request, export: bool) -> PageResult[SmsLogRespVO]:
        """@Valid SmsLogPageReqVO，再判定权限；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        channel_id, template_id = binder.int64("channelId"), binder.int64("templateId")
        mobile, send_status = binder.string("mobile"), binder.int32("sendStatus")
        send_time, receive_status = binder.time_range("sendTime", FORMAT_FIRST), binder.int32("receiveStatus")
        receive_time = binder.time_range("receiveTime", FORMAT_FIRST)
        binder.check()
        await authorize(request)
        result = await service.get_sms_log_page(
            export_page(page) if export else page,
            channel_id=channel_id,
            template_id=template_id,
            mobile=mobile,
            send_status=send_status,
            send_time=send_time,
            receive_status=receive_status,
            receive_time=receive_time,
        )
        return result.map(SmsLogRespVO.of)

    @routes.route(
        "GET",
        "/system/sms-log/page",
        require_permission("system:sms-log:query"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "receiveTime": list[str] | None,
            "channelId": int | None,
            "templateId": int | None,
            "mobile": str | None,
            "sendStatus": int | None,
            "sendTime": list[str] | None,
            "receiveStatus": int | None,
        },
        result=PageResult[SmsLogRespVO],
    )
    async def get_sms_log_page(request: Request) -> Response:
        return success((await log_page(request, False)).to_wire())

    @routes.route(
        "GET",
        "/system/sms-log/export-excel",
        require_permission("system:sms-log:export"),
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "receiveTime": list[str] | None,
            "channelId": int | None,
            "templateId": int | None,
            "mobile": str | None,
            "sendStatus": int | None,
            "sendTime": list[str] | None,
            "receiveStatus": int | None,
        },
    )
    async def export_sms_log_excel(request: Request) -> Response:
        """SmsLogController#exportSmsLogExcel：短信日志.xls，工作表「数据」。短信参数列是 JsonConvert
        （JsonUtils#toJsonString，null 不写单元格）；验证码模板的验证码与分页一样遮蔽。"""
        result = await log_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet("数据", *_SMS_LOG_HEADERS)
        for row in result.items:
            params = row.template_params.text
            sheet.add(
                long(row.id),
                long(row.channel_id),
                text(row.channel_code),
                long(row.template_id),
                text(row.template_code),
                await dict_cell(lookup, DICT_TYPE_SMS_TEMPLATE_TYPE, row.template_type),
                text(row.template_content),
                EMPTY if params == "null" else text(params),
                text(row.api_template_id),
                text(row.mobile),
                long(row.user_id),
                await dict_cell(lookup, DICT_TYPE_USER_TYPE, row.user_type),
                await dict_cell(lookup, DICT_TYPE_SMS_SEND_STATUS, row.send_status),
                date_time(row.send_time),
                text(row.api_send_code),
                text(row.api_send_msg),
                text(row.api_request_id),
                text(row.api_serial_no),
                await dict_cell(lookup, DICT_TYPE_SMS_RECEIVE_STATUS, row.receive_status),
                date_time(row.receive_time),
                text(row.api_receive_code),
                text(row.api_receive_msg),
                date_time(row.create_time),
            )
        return await write("短信日志.xls", sheet)

    @routes.route(
        "GET", "/system/sms-log/get", require_permission("system:sms-log:query"), query={"id": int}, result=SmsLogRespVO
    )
    async def get_sms_log(request: Request) -> Response:
        log_id = required_long(await Params.of(request), "id")
        await authorize(request)
        row = await service.get_sms_log(log_id)
        return success(SmsLogRespVO.of(row) if row is not None else None)


def _register_callback(routes: RouteGroup, service: SmsService) -> None:
    """SmsCallbackController：免登录、免租户。阿里云、腾讯云用 ServletUtils.getBody（空请求体按空串交给解析，解析
    失败为系统异常）；华为云、七牛云用 `@RequestBody String`（空请求体报「请求参数类型错误: request body 缺失」）。
    表单 POST 的请求体已由 API 日志按参数表读走（Java 的 ApiAccessLogFilter 同样先取参数）：`@RequestBody` 读到按
    参数表重新拼成的请求体，getBody 读到空串。"""

    def callback(channel_code: str, required_body: bool) -> Callable[[Request], Awaitable[Response]]:
        async def handle(request: Request) -> Response:
            form = await form_post_body(request)
            if form is not None:
                text = form if required_body else ""
            else:
                body = await read_body(request)
                if len(body) > CALLBACK_BODY_LIMIT:
                    raise ServiceException(400, "请求体过大，请调整后重试")
                text = body.decode("utf-8", "replace")
            if required_body and text == "":
                raise ServiceException(400, _BODY_MISSING)
            await service.receive_sms_status(channel_code, text)
            return success(True)

        return handle

    for vendor, channel_code, required_body in (
        ("aliyun", CHANNEL_ALIYUN, False),
        ("tencent", CHANNEL_TENCENT, False),
        ("huawei", CHANNEL_HUAWEI, True),
        ("qiniu", CHANNEL_QINIU, True),
    ):
        register_callback = routes.route(
            "POST",
            f"/system/sms/callback/{vendor}",
            PERMIT_ALL_TENANT_IGNORE,
            raw_required=required_body,
            result=bool,
        )
        register_callback(callback(channel_code, required_body))
