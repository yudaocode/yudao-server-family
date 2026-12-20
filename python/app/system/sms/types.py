"""短信渠道客户端与服务共用的类型（同 Go 参照 `system/sms/types.go`）。

四张表（system_sms_channel、system_sms_template、system_sms_log、system_sms_code）都标注 @TenantIgnore。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from app.framework.common.util.json import JsonValue

# 渠道编码，对应 Java SmsChannelEnum
CHANNEL_DEBUG_DING_TALK = "DEBUG_DING_TALK"
CHANNEL_ALIYUN = "ALIYUN"
CHANNEL_TENCENT = "TENCENT"
CHANNEL_HUAWEI = "HUAWEI"
CHANNEL_QINIU = "QINIU"
CHANNEL_CODES = (CHANNEL_DEBUG_DING_TALK, CHANNEL_ALIYUN, CHANNEL_TENCENT, CHANNEL_HUAWEI, CHANNEL_QINIU)

# 短信模板的审核状态，对应 Java SmsTemplateAuditStatusEnum
AUDIT_CHECKING = 1
AUDIT_SUCCESS = 2
AUDIT_FAIL = 3


@dataclass(frozen=True)
class KeyValue:
    """有序的模板参数（Java KeyValue<String, Object>），值是 Jackson 读到的 Map 成员（`json_value` 的 Java 对象
    模型）。"""

    key: str
    value: JsonValue


@dataclass(frozen=True)
class ChannelProperties:
    """渠道配置，对应 Java SmsChannelProperties（由 SmsChannelDO 复制）。"""

    id: int
    code: str
    signature: str | None = None
    api_key: str | None = field(default=None, repr=False)
    api_secret: str | None = field(default=None, repr=False)
    callback_url: str | None = None


@dataclass(frozen=True)
class SendResult:
    """发送结果，对应 Java SmsSendRespDTO（字段为 null 时为 None）。"""

    success: bool
    api_code: str | None = None
    api_msg: str | None = None
    api_request_id: str | None = None
    serial_no: str | None = None


@dataclass(frozen=True)
class ReceiveResult:
    """接收结果，对应 Java SmsReceiveRespDTO。receive_time 是 Java LocalDateTime 的墙上时间（不带时区，按服务配置的
    时区解释，同数据库读写）。"""

    success: bool | None = None
    error_code: str | None = None
    error_msg: str | None = None
    mobile: str | None = None
    receive_time: datetime | None = None
    serial_no: str | None = None
    log_id: int | None = None


@dataclass(frozen=True)
class TemplateResult:
    """渠道侧的短信模板，对应 Java SmsTemplateRespDTO。"""

    id: str | None = None
    content: str | None = None
    audit_status: int | None = None
    audit_reason: str | None = None


class SmsClient(Protocol):
    """渠道客户端，对应 Java SmsClient。"""

    async def send_sms(self, log_id: int, mobile: str, api_template_id: str, params: list[KeyValue]) -> SendResult:
        """发送短信。抛出的异常对应 Java sendSms 抛出的异常（调用方记 EXCEPTION）。"""
        ...

    def parse_receive_status(self, text: str) -> list[ReceiveResult]:
        """解析回调报文。抛出的异常对应 Java 解析时抛出的异常（回调按系统异常）。"""
        ...

    async def get_sms_template(self, api_template_id: str) -> TemplateResult | None:
        """查询渠道侧模板，None 表示不存在。抛出 JavaError 时调用方把 `str(error)`（Java
        ExceptionUtil.getRootCauseMessage 的「类名: 消息」）拼进 1_002_012_002；其它异常按 Go 参照的文案处理。"""
        ...


class JavaError(Exception):
    """带 Java 异常类名的错误，`str()` 为 ExceptionUtil.getRootCauseMessage 的「类名: 消息」。用于 Java 里由 Assert、
    switch default 等抛出、文案确定的异常。"""

    def __init__(self, java_class: str, message: str) -> None:
        super().__init__(f"{java_class}: {message}")
        self.java_class = java_class
        self.message = message


def illegal_argument(message: str) -> JavaError:
    """Hutool Assert 与 IllegalArgumentException 的错误。"""
    return JavaError("IllegalArgumentException", message)
