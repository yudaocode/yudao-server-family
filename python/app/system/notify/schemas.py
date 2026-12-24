from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from sqlalchemy import RowMapping

from app.framework.common.enums import STATUS_VALUES
from app.framework.common.util.json import write_json
from app.framework.web.encoding import RawJson
from app.framework.web.request import Int32, Int64, JavaMap, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import InEnum, NotEmpty, NotNull
from app.system.notify.params import decode_params, decode_template_params


class NotifyTemplateSaveReqVO(ReqModel):
    """管理后台 - 站内信模版创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotEmpty("模版名称不能为空")] = None
    code: Annotated[str | None, NotNull("模版编码不能为空")] = None
    type: Annotated[int | None, Int32, NotNull("模版类型不能为空")] = None
    nickname: Annotated[str | None, NotEmpty("发送人名称不能为空")] = None
    content: Annotated[str | None, NotEmpty("模版内容不能为空")] = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空"), InEnum(STATUS_VALUES, "状态必须是 {value}")] = None
    remark: str | None = None


class NotifyTemplateSendReqVO(ReqModel):
    """管理后台 - 站内信模板的发送 Request VO。templateParams 是 `Map<String, Object>`，成员保持 JSON 原值。"""

    user_id: Annotated[int | None, Int64, NotNull("用户id不能为空")] = None
    user_type: Annotated[int | None, Int32, NotNull("用户类型不能为空")] = None
    template_code: Annotated[str | None, NotEmpty("模板编码不能为空")] = None
    template_params: Annotated[dict[str, Any] | None, JavaMap] = None


class NotifyTemplateRespVO(RespModel):
    id: int
    name: str | None
    code: str | None
    type: int
    nickname: str | None
    content: str | None
    params: list[str | None] | None
    status: int
    remark: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> NotifyTemplateRespVO:
        """params 列不是字符串数组时报错（Java JacksonTypeHandler 解析失败，按系统异常）。"""
        return cls(
            id=row["id"],
            name=row["name"],
            code=row["code"],
            type=row["type"],
            nickname=row["nickname"],
            content=row["content"],
            params=decode_params(row["params"]),
            status=row["status"],
            remark=row["remark"],
            create_time=row["create_time"],
        )


class NotifyTemplateSimpleRespVO(RespModel):
    id: int
    name: str | None
    code: str | None

    @classmethod
    def of(cls, row: RowMapping) -> NotifyTemplateSimpleRespVO:
        # Java 查询整行时就解析 JSON 列，内容不合法时报错
        decode_params(row["params"])
        return cls(id=row["id"], name=row["name"], code=row["code"])


class NotifyMessageRespVO(RespModel):
    id: int
    user_id: int
    user_type: int
    template_id: int
    template_code: str | None
    template_nickname: str | None
    template_content: str | None
    template_type: int
    # 库里的 JSON 按 Map<String, Object> 读回后，由 yudao ObjectMapper 写出（Long 超出安全范围写字符串、Double 按
    # Java 文本）
    template_params: RawJson
    read_status: bool
    read_time: datetime | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> NotifyMessageRespVO:
        """template_params 不是 JSON 对象时报错（JacksonTypeHandler 解析失败，按系统异常）。"""
        return cls(
            id=row["id"],
            user_id=row["user_id"],
            user_type=row["user_type"],
            template_id=row["template_id"],
            template_code=row["template_code"],
            template_nickname=row["template_nickname"],
            template_content=row["template_content"],
            template_type=row["template_type"],
            template_params=RawJson(write_json(decode_template_params(row["template_params"]))),
            read_status=bool(row["read_status"]),
            read_time=row["read_time"],
            create_time=row["create_time"],
        )
