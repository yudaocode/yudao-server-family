from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from sqlalchemy import RowMapping

from app.framework.common.util.json import JsonValue, object_string, write_json
from app.framework.web.encoding import RawJson
from app.framework.web.request import Int32, Int64, JavaMap, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import NotNull, Url
from app.system.enums import SMS_SCENE_TEMPLATE_CODES
from app.system.notify.params import decode_params, decode_template_params

# 短信日志里遮蔽后的验证码（日志的正文与参数只存它，渠道收到原值）
MASKED_VALUE = "******"
# 认证验证码模板的参数名（SmsCodeServiceImpl#sendSmsCode 的 "code"）
CODE_PARAM = "code"

_CODE_TEMPLATES = frozenset(SMS_SCENE_TEMPLATE_CODES.values())


class SmsChannelSaveReqVO(ReqModel):
    """管理后台 - 短信渠道创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    signature: Annotated[str | None, NotNull("短信签名不能为空")] = None
    code: Annotated[str | None, NotNull("渠道编码不能为空")] = None
    status: Annotated[int | None, Int32, NotNull("启用状态不能为空")] = None
    remark: str | None = None
    api_key: Annotated[str | None, NotNull("短信 API 的账号不能为空")] = None
    api_secret: str | None = None
    callback_url: Annotated[str | None, Url("回调 URL 格式不正确")] = None


class SmsTemplateSaveReqVO(ReqModel):
    """管理后台 - 短信模板创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    type: Annotated[int | None, Int32, NotNull("短信类型不能为空")] = None
    status: Annotated[int | None, Int32, NotNull("开启状态不能为空")] = None
    code: Annotated[str | None, NotNull("模板编码不能为空")] = None
    name: Annotated[str | None, NotNull("模板名称不能为空")] = None
    content: Annotated[str | None, NotNull("模板内容不能为空")] = None
    remark: str | None = None
    api_template_id: Annotated[str | None, NotNull("短信 API 的模板编号不能为空")] = None
    channel_id: Annotated[int | None, Int64, NotNull("短信渠道编号不能为空")] = None


class SmsTemplateSendReqVO(ReqModel):
    """管理后台 - 短信模板的发送 Request VO。templateParams 是 `Map<String, Object>`，成员保持 JSON 原值。"""

    mobile: Annotated[str | None, NotNull("手机号不能为空")] = None
    template_code: Annotated[str | None, NotNull("模板编码不能为空")] = None
    template_params: Annotated[dict[str, Any] | None, JavaMap] = None


class SmsChannelRespVO(RespModel):
    id: int
    signature: str | None
    code: str | None
    status: int
    remark: str | None
    api_key: str | None
    api_secret: str | None
    callback_url: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> SmsChannelRespVO:
        return cls(
            id=row["id"],
            signature=row["signature"],
            code=row["code"],
            status=row["status"],
            remark=row["remark"],
            api_key=row["api_key"],
            api_secret=row["api_secret"],
            callback_url=row["callback_url"],
            create_time=row["create_time"],
        )


class SmsChannelSimpleRespVO(RespModel):
    id: int
    signature: str | None
    code: str | None

    @classmethod
    def of(cls, row: RowMapping) -> SmsChannelSimpleRespVO:
        return cls(id=row["id"], signature=row["signature"], code=row["code"])


class SmsTemplateRespVO(RespModel):
    id: int
    type: int
    status: int
    code: str | None
    name: str | None
    content: str | None
    params: list[str | None] | None
    remark: str | None
    api_template_id: str | None
    channel_id: int
    channel_code: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> SmsTemplateRespVO:
        """params 列不是字符串数组时报错（Java JacksonTypeHandler 解析失败，按系统异常）。"""
        return cls(
            id=row["id"],
            type=row["type"],
            status=row["status"],
            code=row["code"],
            name=row["name"],
            content=row["content"],
            params=decode_params(row["params"]),
            remark=row["remark"],
            api_template_id=row["api_template_id"],
            channel_id=row["channel_id"],
            channel_code=row["channel_code"],
            create_time=row["create_time"],
        )


class SmsTemplateSimpleRespVO(RespModel):
    id: int
    name: str | None
    code: str | None

    @classmethod
    def of(cls, row: RowMapping) -> SmsTemplateSimpleRespVO:
        # Java 查询整行时就解析 JSON 列，内容不合法时报错
        decode_params(row["params"])
        return cls(id=row["id"], name=row["name"], code=row["code"])


def mask_stored_code(
    template_code: str, params: dict[str, JsonValue] | None, content: str
) -> tuple[dict[str, JsonValue] | None, str]:
    """认证验证码模板的日志读出时遮蔽验证码（同 Go 参照）：参数里的 code 换成 MASKED_VALUE，正文里出现的该值同样替换
    （宁可多遮），库里 Java 或旧版写入的明文不返回。其它模板原样返回。"""
    if template_code not in _CODE_TEMPLATES or params is None:
        return params, content
    value = params.get(CODE_PARAM)
    if value is None:
        return params, content
    text = object_string(value)
    if text and text != MASKED_VALUE:
        content = content.replace(text, MASKED_VALUE)
    return {**params, CODE_PARAM: MASKED_VALUE}, content


class SmsLogRespVO(RespModel):
    """templateParams 按库里的 JSON 读回（`Map<String, Object>`），不是 JSON 对象时报错（按系统异常）。"""

    id: int
    channel_id: int
    channel_code: str | None
    template_id: int
    template_code: str | None
    template_type: int
    template_content: str | None
    template_params: RawJson
    api_template_id: str | None
    mobile: str | None
    user_id: int | None
    user_type: int | None
    send_status: int
    send_time: datetime | None
    api_send_code: str | None
    api_send_msg: str | None
    api_request_id: str | None
    api_serial_no: str | None
    receive_status: int
    receive_time: datetime | None
    api_receive_code: str | None
    api_receive_msg: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> SmsLogRespVO:
        params, content = mask_stored_code(
            row["template_code"], decode_template_params(row["template_params"]), row["template_content"]
        )
        return cls(
            id=row["id"],
            channel_id=row["channel_id"],
            channel_code=row["channel_code"],
            template_id=row["template_id"],
            template_code=row["template_code"],
            template_type=row["template_type"],
            template_content=content,
            template_params=RawJson(write_json(params)),
            api_template_id=row["api_template_id"],
            mobile=row["mobile"],
            user_id=row["user_id"],
            user_type=row["user_type"],
            send_status=row["send_status"],
            send_time=row["send_time"],
            api_send_code=row["api_send_code"],
            api_send_msg=row["api_send_msg"],
            api_request_id=row["api_request_id"],
            api_serial_no=row["api_serial_no"],
            receive_status=row["receive_status"],
            receive_time=row["receive_time"],
            api_receive_code=row["api_receive_code"],
            api_receive_msg=row["api_receive_msg"],
            create_time=row["create_time"],
        )
