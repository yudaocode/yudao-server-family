from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from sqlalchemy import RowMapping

from app.framework.common.util.json import write_json
from app.framework.web.encoding import RawJson
from app.framework.web.request import Int32, Int64, JavaMap, NullableStringList, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import Email, Max, Min, NotEmpty, NotNull
from app.system.mail.format import split_mails
from app.system.notify.params import decode_params, decode_template_params


class MailAccountSaveReqVO(ReqModel):
    """管理后台 - 邮箱账号创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    mail: Annotated[str | None, NotNull("邮箱不能为空"), Email("必须是 Email 格式")] = None
    username: Annotated[str | None, NotNull("用户名不能为空")] = None
    password: Annotated[str | None, NotNull("密码必填")] = None
    host: Annotated[str | None, NotNull("SMTP 服务器域名不能为空")] = None
    port: Annotated[int | None, Int32, NotNull("SMTP 服务器端口不能为空")] = None
    ssl_enable: Annotated[bool | None, NotNull("是否开启 ssl 必填")] = None
    starttls_enable: Annotated[bool | None, NotNull("是否开启 starttls 必填")] = None
    timeout: Annotated[
        int | None,
        Int32,
        NotNull("SMTP 读取超时不能为空"),
        Min(0, "SMTP 读取超时不能小于 0"),
        Max(65535, "SMTP 读取超时不能大于 65535"),
    ] = None


class MailTemplateSaveReqVO(ReqModel):
    """管理后台 - 邮件模版创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotNull("名称不能为空")] = None
    code: Annotated[str | None, NotNull("模版编号不能为空")] = None
    account_id: Annotated[int | None, Int64, NotNull("发送的邮箱账号编号不能为空")] = None
    nickname: str | None = None
    title: Annotated[str | None, NotEmpty("标题不能为空")] = None
    content: Annotated[str | None, NotEmpty("内容不能为空")] = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空")] = None
    remark: str | None = None


class MailTemplateSendReqVO(ReqModel):
    """管理后台 - 邮件发送 Req VO。收件人是 `List<String>`（null 成员保留，发送时按非法邮箱丢弃），templateParams 是
    `Map<String, Object>`，成员保持 JSON 原值。"""

    to_mails: Annotated[list[str | None] | None, NullableStringList, NotEmpty("接收邮箱不能为空")] = None
    cc_mails: Annotated[list[str | None] | None, NullableStringList] = None
    bcc_mails: Annotated[list[str | None] | None, NullableStringList] = None
    template_code: Annotated[str | None, NotNull("模板编码不能为空")] = None
    template_params: Annotated[dict[str, Any] | None, JavaMap] = None


class MailAccountRespVO(RespModel):
    """含明文密码（同 Java）。"""

    id: int
    mail: str | None
    username: str | None
    password: str | None
    host: str | None
    port: int
    ssl_enable: bool
    starttls_enable: bool
    timeout: int
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> MailAccountRespVO:
        return cls(
            id=row["id"],
            mail=row["mail"],
            username=row["username"],
            password=row["password"],
            host=row["host"],
            port=row["port"],
            ssl_enable=bool(row["ssl_enable"]),
            starttls_enable=bool(row["starttls_enable"]),
            timeout=row["timeout"],
            create_time=row["create_time"],
        )


class MailAccountSimpleRespVO(RespModel):
    id: int
    mail: str | None

    @classmethod
    def of(cls, row: RowMapping) -> MailAccountSimpleRespVO:
        return cls(id=row["id"], mail=row["mail"])


class MailTemplateRespVO(RespModel):
    id: int
    name: str | None
    code: str | None
    account_id: int
    nickname: str | None
    title: str | None
    content: str | None
    params: list[str | None] | None
    status: int
    remark: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> MailTemplateRespVO:
        """params 列不是字符串数组时报错（Java JacksonTypeHandler 解析失败，按系统异常）。"""
        return cls(
            id=row["id"],
            name=row["name"],
            code=row["code"],
            account_id=row["account_id"],
            nickname=row["nickname"],
            title=row["title"],
            content=row["content"],
            params=decode_params(row["params"]),
            status=row["status"],
            remark=row["remark"],
            create_time=row["create_time"],
        )


class MailTemplateSimpleRespVO(RespModel):
    id: int
    name: str | None
    code: str | None

    @classmethod
    def of(cls, row: RowMapping) -> MailTemplateSimpleRespVO:
        # Java 查询整行时就解析 JSON 列，内容不合法时报错
        decode_params(row["params"])
        return cls(id=row["id"], name=row["name"], code=row["code"])


class MailLogRespVO(RespModel):
    """收件人列按 StrUtil.splitTrim 拆分；templateParams 按库里的 JSON 读回（`Map<String, Object>`），不是 JSON 对象时
    报错（按系统异常）。"""

    id: int
    user_id: int | None
    user_type: int | None
    to_mails: list[str] | None
    cc_mails: list[str] | None
    bcc_mails: list[str] | None
    account_id: int
    from_mail: str | None
    template_id: int
    template_code: str | None
    template_nickname: str | None
    template_title: str | None
    template_content: str | None
    template_params: RawJson
    send_status: int
    send_time: datetime | None
    send_message_id: str | None
    send_exception: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> MailLogRespVO:
        return cls(
            id=row["id"],
            user_id=row["user_id"],
            user_type=row["user_type"],
            to_mails=split_mails(row["to_mails"]),
            cc_mails=split_mails(row["cc_mails"]),
            bcc_mails=split_mails(row["bcc_mails"]),
            account_id=row["account_id"],
            from_mail=row["from_mail"],
            template_id=row["template_id"],
            template_code=row["template_code"],
            template_nickname=row["template_nickname"],
            template_title=row["template_title"],
            template_content=row["template_content"],
            template_params=RawJson(write_json(decode_template_params(row["template_params"]))),
            send_status=row["send_status"],
            send_time=row["send_time"],
            send_message_id=row["send_message_id"],
            send_exception=row["send_exception"],
            create_time=row["create_time"],
        )
