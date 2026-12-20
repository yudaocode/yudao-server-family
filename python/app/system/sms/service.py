"""短信渠道、模板、日志、发送与回调，对应 Java SmsChannelServiceImpl、SmsTemplateServiceImpl、SmsLogServiceImpl、
SmsSendServiceImpl（规则同 Go 参照 `system/sms/service.go`、`send.go`）。

四张表都忽略租户。Java 的 SmsClientFactory 按渠道编号缓存客户端（配置变化时刷新），模板按编码缓存在 Redis
（sms_template，修改、删除时清空）；这里每次查库并新建客户端（与 Go 参照相同），经接口的结果相同。发送在请求内完成
校验并写日志，模板与渠道都开启时写 INIT 日志后在后台发送（Java 经 MQ 消费线程异步发送），回写结果；后台发送不随请求
取消，停止服务时有界地等待，超时的取消（日志保持 INIT，与 Java 进程退出时一样）。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.common.util.json import JsonValue, from_body, write_json
from app.framework.db import Database, auto_id
from app.framework.security import USER_TYPE_ADMIN
from app.framework.web.params import TimeRange
from app.system.error_code import (
    SMS_CHANNEL_DISABLE,
    SMS_CHANNEL_HAS_CHILDREN,
    SMS_CHANNEL_NOT_EXISTS,
    SMS_SEND_MOBILE_NOT_EXISTS,
    SMS_SEND_MOBILE_TEMPLATE_PARAM_MISS,
    SMS_SEND_TEMPLATE_NOT_EXISTS,
    SMS_TEMPLATE_API_AUDIT_CHECKING,
    SMS_TEMPLATE_API_AUDIT_FAIL,
    SMS_TEMPLATE_API_ERROR,
    SMS_TEMPLATE_API_NOT_FOUND,
    SMS_TEMPLATE_CODE_DUPLICATE,
    SMS_TEMPLATE_NOT_EXISTS,
    STATUS_DISABLE,
    STATUS_ENABLE,
)
from app.system.notify.params import (
    decode_params,
    encode_params,
    format_notify_template_content,
    parse_template_content_params,
)
from app.system.sms import repository
from app.system.sms.client import ClientOptions, new_client
from app.system.sms.schemas import MASKED_VALUE, SmsChannelSaveReqVO, SmsTemplateSaveReqVO
from app.system.sms.types import (
    AUDIT_CHECKING,
    AUDIT_FAIL,
    AUDIT_SUCCESS,
    ChannelProperties,
    JavaError,
    KeyValue,
    ReceiveResult,
    SmsClient,
)

logger = logging.getLogger(__name__)

# SmsSendStatusEnum
SEND_STATUS_INIT = 0
SEND_STATUS_SUCCESS = 10
SEND_STATUS_FAILURE = 20
SEND_STATUS_IGNORE = 30

# SmsReceiveStatusEnum
RECEIVE_STATUS_INIT = 0
RECEIVE_STATUS_SUCCESS = 10
RECEIVE_STATUS_FAILURE = 20

# 后台发送一条短信时渠道请求的上限
SEND_TIMEOUT_SECONDS = 120.0
# 停止服务时取消后台发送后，再等它们收尾的时间
STOP_GRACE_SECONDS = 1.0

# 按管理员编号取手机号（SmsSendServiceImpl#sendSingleSmsToAdmin 用 AdminUserService#getUser）
UserMobileLookup = Callable[[int], Awaitable[str | None]]


class SmsTemplateParamsNullError(RuntimeError):
    """模板有参数而 templateParams 为 null，或模板的 params 列为 null：Java 遍历时空指针（系统异常）。"""


class SmsClientError(RuntimeError):
    """建不出渠道客户端（渠道不存在：Java 空指针，系统异常）。"""


def root_cause_message(error: BaseException) -> str:
    """ExceptionUtil.getRootCauseMessage：带 Java 类名的错误为「类名: 消息」，其它取 Python 的错误文案（没有文案时
    用异常类名）。"""
    if isinstance(error, JavaError):
        return str(error)
    return str(error) or type(error).__name__


def properties_of(channel: RowMapping) -> ChannelProperties:
    """SmsChannelServiceImpl#getSmsClient：BeanUtils 把渠道复制成 SmsChannelProperties。"""
    return ChannelProperties(
        id=channel["id"],
        code=channel["code"],
        signature=channel["signature"],
        api_key=channel["api_key"],
        api_secret=channel["api_secret"],
        callback_url=channel["callback_url"],
    )


def build_template_params(template: RowMapping, params: dict[str, JsonValue] | None) -> list[KeyValue]:
    """SmsSendServiceImpl#buildTemplateParams：按模板的参数名顺序（可重复）取值，值为 null 时报缺失。"""
    keys = decode_params(template["params"])
    if keys is None:
        raise SmsTemplateParamsNullError(f"短信模板 {template['id']} 的 params 为 null")
    result: list[KeyValue] = []
    for key in keys:
        if params is None:
            raise SmsTemplateParamsNullError(f"短信模板 {template['code']} 有参数，templateParams 为 null")
        # 历史数据里的 null 参数名：Map#get(null) 为 null，报「模板参数(null)缺失」
        if key is None:
            raise ServiceException.of(SMS_SEND_MOBILE_TEMPLATE_PARAM_MISS, "null")
        value = params.get(key)
        if value is None:
            raise ServiceException.of(SMS_SEND_MOBILE_TEMPLATE_PARAM_MISS, key)
        result.append(KeyValue(key, value))
    return result


class SmsService:
    def __init__(self, database: Database, client_options: ClientOptions | None = None) -> None:
        self._db = database
        self._options = client_options or ClientOptions(time_zone=database.time_zone)
        self._sending: set[asyncio.Task[None]] = set()

    # ========== 短信渠道 ==========

    async def create_sms_channel(self, operator: int | None, req: SmsChannelSaveReqVO) -> int:
        """SmsChannelServiceImpl#createSmsChannel：BeanUtils 同名复制（含 id）。"""
        values = {
            "signature": req.signature,
            "code": req.code,
            "status": req.status,
            "remark": req.remark,
            "api_key": req.api_key,
            "api_secret": req.api_secret,
            "callback_url": req.callback_url,
        } | auto_id(req.id)
        async with self._db.session() as session, session.begin():
            return await repository.insert_channel(session, values, self._db.now(), operator)

    async def update_sms_channel(self, operator: int | None, req: SmsChannelSaveReqVO) -> None:
        """SmsChannelServiceImpl#updateSmsChannel：id 为 null 时查不到，报渠道不存在；remark、apiSecret、callbackUrl
        为 null 时不写。"""
        values: dict[str, Any] = {
            "signature": req.signature,
            "code": req.code,
            "status": req.status,
            "api_key": req.api_key,
        }
        optional = (("remark", req.remark), ("api_secret", req.api_secret), ("callback_url", req.callback_url))
        for column, value in optional:
            if value is not None:
                values[column] = value
        async with self._db.session() as session, session.begin():
            if req.id is None or await repository.select_channel_by_id(session, req.id) is None:
                raise ServiceException.of(SMS_CHANNEL_NOT_EXISTS)
            await repository.update_channel(session, req.id, values, self._db.now(), operator)

    async def delete_sms_channel(self, operator: int | None, channel_id: int) -> None:
        """SmsChannelServiceImpl#deleteSmsChannel：先校验存在，再校验没有模板使用该渠道。"""
        async with self._db.session() as session, session.begin():
            if await repository.select_channel_by_id(session, channel_id) is None:
                raise ServiceException.of(SMS_CHANNEL_NOT_EXISTS)
            if await repository.count_template_by_channel_id(session, channel_id) > 0:
                raise ServiceException.of(SMS_CHANNEL_HAS_CHILDREN)
            await repository.delete_channels(session, [channel_id], self._db.now(), operator)

    async def delete_sms_channel_list(self, operator: int | None, ids: Sequence[int]) -> None:
        """SmsChannelServiceImpl#deleteSmsChannelList：不校验存在，逐个校验没有模板使用，空集合不删；null 成员匹配
        不到行。"""
        async with self._db.session() as session, session.begin():
            for channel_id in ids:
                if await repository.count_template_by_channel_id(session, channel_id) > 0:
                    raise ServiceException.of(SMS_CHANNEL_HAS_CHILDREN)
            await repository.delete_channels(session, ids, self._db.now(), operator)

    async def get_sms_channel(self, channel_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_channel_by_id(session, channel_id)

    async def get_sms_channel_list(self) -> list[RowMapping]:
        """SmsChannelController#getSimpleSmsChannelList：全部渠道（含关闭的），按编号排序。"""
        async with self._db.session() as session:
            return await repository.select_channel_list(session)

    async def get_sms_channel_page(
        self, page: PageParam, *, signature: str | None, status: int | None, create_time: TimeRange
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_channel_page(
                session, page, signature=signature, status=status, create_time=create_time
            )

    def _client_of(self, channel: RowMapping) -> SmsClient:
        return new_client(properties_of(channel), self._options)

    async def _client_of_channel(self, channel_id: int) -> SmsClient:
        """SmsChannelServiceImpl#getSmsClient(id)：渠道不存在时 Java 空指针（系统异常）。"""
        channel = await self.get_sms_channel(channel_id)
        if channel is None:
            raise SmsClientError(f"短信渠道 {channel_id} 不存在，无法创建客户端")
        return self._client_of(channel)

    def _client_of_code(self, code: str) -> SmsClient:
        """SmsClientFactoryImpl 构造时按渠道编码建的客户端（apiKey「default default」、apiSecret「default」），只用来
        解析回调。"""
        properties = ChannelProperties(id=0, code=code, api_key="default default", api_secret="default")
        return new_client(properties, self._options)

    # ========== 短信模板 ==========

    async def create_sms_template(self, operator: int | None, req: SmsTemplateSaveReqVO) -> int:
        """SmsTemplateServiceImpl#createSmsTemplate：校验渠道 → 编码唯一 → 渠道侧模板；参数名从内容解析，渠道编码
        取自渠道。"""
        assert req.channel_id is not None and req.code is not None and req.api_template_id is not None
        async with self._db.session() as session:
            channel = await self._validate_template_channel(session, req.channel_id)
            await self._validate_code_duplicate(session, None, req.code)
        await self._validate_api_template(req.channel_id, req.api_template_id)
        values = self._template_values(req, channel) | auto_id(req.id)
        async with self._db.session() as session, session.begin():
            return await repository.insert_template(session, values, self._db.now(), operator)

    async def update_sms_template(self, operator: int | None, req: SmsTemplateSaveReqVO) -> None:
        """SmsTemplateServiceImpl#updateSmsTemplate：校验存在 → 渠道 → 编码唯一 → 渠道侧模板；remark 为 null 时
        不写。"""
        assert req.channel_id is not None and req.code is not None and req.api_template_id is not None
        if req.id is None:
            raise ServiceException.of(SMS_TEMPLATE_NOT_EXISTS)
        async with self._db.session() as session:
            if await repository.select_template_by_id(session, req.id) is None:
                raise ServiceException.of(SMS_TEMPLATE_NOT_EXISTS)
            channel = await self._validate_template_channel(session, req.channel_id)
            await self._validate_code_duplicate(session, req.id, req.code)
        await self._validate_api_template(req.channel_id, req.api_template_id)
        values = self._template_values(req, channel)
        if values["remark"] is None:
            del values["remark"]
        async with self._db.session() as session, session.begin():
            await repository.update_template(session, req.id, values, self._db.now(), operator)

    @staticmethod
    def _template_values(req: SmsTemplateSaveReqVO, channel: RowMapping) -> dict[str, Any]:
        assert req.content is not None
        return {
            "type": req.type,
            "status": req.status,
            "code": req.code,
            "name": req.name,
            "content": req.content,
            "params": encode_params(parse_template_content_params(req.content)),
            "remark": req.remark,
            "api_template_id": req.api_template_id,
            "channel_id": req.channel_id,
            "channel_code": channel["code"],
        }

    @staticmethod
    async def _validate_template_channel(session: AsyncSession, channel_id: int) -> RowMapping:
        """SmsTemplateServiceImpl#validateSmsChannel：渠道不存在、或状态为关闭时报错。"""
        channel = await repository.select_channel_by_id(session, channel_id)
        if channel is None:
            raise ServiceException.of(SMS_CHANNEL_NOT_EXISTS)
        if channel["status"] == STATUS_DISABLE:
            raise ServiceException.of(SMS_CHANNEL_DISABLE)
        return channel

    @staticmethod
    async def _validate_code_duplicate(session: AsyncSession, template_id: int | None, code: str) -> None:
        """SmsTemplateServiceImpl#validateSmsTemplateCodeDuplicate（selectByCode 为 selectOne，多行时按系统异常）。"""
        found = await repository.select_template_by_code(session, code)
        if found is not None and (template_id is None or found["id"] != template_id):
            raise ServiceException.of(SMS_TEMPLATE_CODE_DUPLICATE, code)

    async def _validate_api_template(self, channel_id: int, api_template_id: str) -> None:
        """SmsTemplateServiceImpl#validateApiTemplate：建客户端失败（渠道配置不合法）按系统异常；查询渠道侧模板失败报
        1_002_012_002（原因取 ExceptionUtil.getRootCauseMessage）；查不到、审核中、不通过分别报错，其它审核状态按
        系统异常（Assert.equals）。"""
        client = await self._client_of_channel(channel_id)
        try:
            template = await client.get_sms_template(api_template_id)
        except Exception as error:
            raise ServiceException.of(SMS_TEMPLATE_API_ERROR, root_cause_message(error)) from error
        if template is None:
            raise ServiceException.of(SMS_TEMPLATE_API_NOT_FOUND)
        if template.audit_status == AUDIT_CHECKING:
            raise ServiceException.of(SMS_TEMPLATE_API_AUDIT_CHECKING)
        if template.audit_status == AUDIT_FAIL:
            reason = "null" if template.audit_reason is None else template.audit_reason
            raise ServiceException.of(SMS_TEMPLATE_API_AUDIT_FAIL, reason)
        if template.audit_status != AUDIT_SUCCESS:
            raise RuntimeError(f"短信模板({api_template_id}) 审核状态({template.audit_status}) 不正确")

    async def delete_sms_template(self, operator: int | None, template_id: int) -> None:
        async with self._db.session() as session, session.begin():
            if await repository.select_template_by_id(session, template_id) is None:
                raise ServiceException.of(SMS_TEMPLATE_NOT_EXISTS)
            await repository.delete_templates(session, [template_id], self._db.now(), operator)

    async def delete_sms_template_list(self, operator: int | None, ids: Sequence[int]) -> None:
        """SmsTemplateServiceImpl#deleteSmsTemplateList：不校验存在，空集合不删。"""
        async with self._db.session() as session, session.begin():
            await repository.delete_templates(session, ids, self._db.now(), operator)

    async def get_sms_template(self, template_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_template_by_id(session, template_id)

    async def get_sms_template_page(
        self,
        page: PageParam,
        *,
        template_type: int | None,
        status: int | None,
        code: str | None,
        content: str | None,
        api_template_id: str | None,
        channel_id: int | None,
        create_time: TimeRange,
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_template_page(
                session,
                page,
                template_type=template_type,
                status=status,
                code=code,
                content=content,
                api_template_id=api_template_id,
                channel_id=channel_id,
                create_time=create_time,
            )

    async def get_sms_template_list_by_status(self, status: int) -> list[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_template_list_by_status(session, status)

    # ========== 短信日志 ==========

    async def get_sms_log(self, log_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_log_by_id(session, log_id)

    async def get_sms_log_page(
        self,
        page: PageParam,
        *,
        channel_id: int | None,
        template_id: int | None,
        mobile: str | None,
        send_status: int | None,
        send_time: TimeRange,
        receive_status: int | None,
        receive_time: TimeRange,
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_log_page(
                session,
                page,
                channel_id=channel_id,
                template_id=template_id,
                mobile=mobile,
                send_status=send_status,
                send_time=send_time,
                receive_status=receive_status,
                receive_time=receive_time,
            )

    # ========== 发送 ==========

    async def send_single_sms_to_admin(
        self,
        operator: int | None,
        *,
        mobile: str,
        user_id: int | None,
        lookup: UserMobileLookup | None,
        template_code: str,
        template_params: dict[str, Any] | None,
    ) -> int:
        """SmsSendServiceImpl#sendSingleSmsToAdmin：mobile 为空时取用户的手机号（userId 为 null 时查不到）。"""
        if mobile == "" and user_id is not None and lookup is not None:
            found = await lookup(user_id)
            if found is not None:
                mobile = found
        params = None if template_params is None else from_body(template_params)
        assert params is None or isinstance(params, dict)
        return await self.send_single_sms(
            operator,
            mobile=mobile,
            user_id=user_id,
            user_type=USER_TYPE_ADMIN,
            template_code=template_code,
            template_params=params,
        )

    async def send_single_sms(
        self,
        operator: int | None,
        *,
        mobile: str,
        user_id: int | None,
        user_type: int | None,
        template_code: str,
        template_params: dict[str, JsonValue] | None,
        mask_key: str | None = None,
    ) -> int:
        """SmsSendServiceImpl#sendSingleSms：校验模板 → 渠道 → 手机号 → 模板参数；模板与渠道都开启时写 INIT 日志并在
        后台发送，否则写 IGNORE 日志、不发送。templateParams 为 null 而模板有参数时 Java 空指针，按系统异常。

        mask_key 非空时日志的正文与参数把该参数换成 MASKED_VALUE（认证验证码），渠道照常收到原值；Java 原样记录。
        日志的渠道编码取实际发送的渠道（Java 取模板上冗余的渠道编码，渠道改编码后两者不同）。"""
        async with self._db.session() as session:
            template = await repository.select_template_by_code(session, template_code)
            if template is None:
                raise ServiceException.of(SMS_SEND_TEMPLATE_NOT_EXISTS)
            channel = await repository.select_channel_by_id(session, template["channel_id"])
        if channel is None:
            raise ServiceException.of(SMS_CHANNEL_NOT_EXISTS)
        if mobile == "":
            raise ServiceException.of(SMS_SEND_MOBILE_NOT_EXISTS)
        params = build_template_params(template, template_params)
        is_send = template["status"] == STATUS_ENABLE and channel["status"] == STATUS_ENABLE
        log_params = template_params
        if mask_key is not None and log_params is not None:
            log_params = {**log_params, mask_key: MASKED_VALUE}
        values: dict[str, Any] = {
            "channel_id": template["channel_id"],
            "channel_code": channel["code"],
            "template_id": template["id"],
            "template_code": template["code"],
            "template_type": template["type"],
            "template_content": format_notify_template_content(template["content"], log_params),
            "api_template_id": template["api_template_id"],
            "mobile": mobile,
            "user_id": user_id,
            "user_type": user_type,
            "send_status": SEND_STATUS_INIT if is_send else SEND_STATUS_IGNORE,
            "receive_status": RECEIVE_STATUS_INIT,
        }
        # templateParams 为 null 时不写该列（NOT_NULL 字段策略），由数据库报 template_params 没有默认值
        if log_params is not None:
            values["template_params"] = write_json(log_params)
        async with self._db.session() as session, session.begin():
            log_id = await repository.insert_log(session, values, self._db.now(), operator)
        if is_send:
            send = self._do_send_sms(log_id, mobile, template["channel_id"], template["api_template_id"], params)
            self._background(log_id, send)
        return log_id

    def _background(self, log_id: int, send: Coroutine[Any, Any, None]) -> None:
        """在后台执行一次发送：不随请求取消（独立任务、保留强引用），停止服务时由 drain 取消；异常只记日志，短信日志
        保持当时的状态。"""
        task = asyncio.create_task(self._guarded(log_id, send))
        self._sending.add(task)
        task.add_done_callback(self._sending.discard)

    @staticmethod
    async def _guarded(log_id: int, send: Coroutine[Any, Any, None]) -> None:
        try:
            await send
        except asyncio.CancelledError:
            logger.warning("停止服务，短信发送中断", extra={"logId": log_id})
            raise
        except Exception as error:
            # 不带异常原文（可能含手机号、模板参数），只记类型
            logger.error("后台发送短信异常", extra={"logId": log_id, "error": type(error).__name__})

    @property
    def sending_count(self) -> int:
        return len(self._sending)

    async def drain(self, limit_seconds: float) -> bool:
        """停止服务时等待进行中的后台发送，最多 limit_seconds 秒；到时取消仍在进行的发送，再最多等
        STOP_GRACE_SECONDS 让它们退出，返回 False。"""
        pending = set(self._sending)
        if not pending:
            return True
        _, unfinished = await asyncio.wait(pending, timeout=limit_seconds)
        if not unfinished:
            return True
        for task in unfinished:
            task.cancel()
        await asyncio.wait(unfinished, timeout=STOP_GRACE_SECONDS)
        return False

    async def _do_send_sms(
        self, log_id: int, mobile: str, channel_id: int, api_template_id: str, params: list[KeyValue]
    ) -> None:
        """SmsSendServiceImpl#doSendSms（SmsSendConsumer 异步执行）：建不出客户端（渠道已删除、配置不合法）时只记日志，
        短信日志停在 INIT（同 Java，异常在 try 之外）；发送出错记 EXCEPTION 与原因。"""
        try:
            client = await self._client_of_channel(channel_id)
        except Exception as error:
            logger.error(
                "获得短信客户端失败", extra={"logId": log_id, "channelId": channel_id, "error": type(error).__name__}
            )
            return
        try:
            # 渠道请求超时同发送出错（Go 参照为 context 超时），记 EXCEPTION
            async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                result = await client.send_sms(log_id, mobile, api_template_id, params)
            values: dict[str, Any] = {
                "send_status": SEND_STATUS_SUCCESS if result.success else SEND_STATUS_FAILURE,
                "api_send_code": result.api_code,
                "api_send_msg": result.api_msg,
                "api_request_id": result.api_request_id,
                "api_serial_no": result.serial_no,
            }
            await self._shielded_write(log_id, values)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.error("发送短信异常", extra={"logId": log_id, "error": type(error).__name__})
            failure = {
                "send_status": SEND_STATUS_FAILURE,
                "api_send_code": "EXCEPTION",
                "api_send_msg": root_cause_message(error),
            }
            await self._shielded_write(log_id, failure)

    async def _shielded_write(self, log_id: int, values: dict[str, Any]) -> None:
        """SmsLogServiceImpl#updateSmsSendResult（updateById，null 字段不写）：已经发出的短信照常写结果，不随停止服务
        取消。"""
        write = asyncio.ensure_future(self._write_send_result(log_id, values))
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            await asyncio.wait({write}, timeout=STOP_GRACE_SECONDS)
            raise

    async def _write_send_result(self, log_id: int, values: dict[str, Any]) -> None:
        now = self._db.now()
        row = {key: value for key, value in values.items() if value is not None} | {"send_time": now}
        async with self._db.session() as session, session.begin():
            await repository.update_log(session, log_id, row, now)

    # ========== 回调 ==========

    async def receive_sms_status(self, channel_code: str, text: str) -> None:
        """SmsSendServiceImpl#receiveSmsStatus：按渠道编码的客户端解析回调，逐条更新接收结果，遇到错误即停止。只更新
        该渠道发出的日志（Java 只按日志编号或流水号，一个渠道的回调可以改写其它渠道的日志）。"""
        client = self._client_of_code(channel_code)
        results = client.parse_receive_status(text)
        async with self._db.session() as session:
            for result in results:
                async with session.begin():
                    await self._update_receive_result(session, channel_code, result)

    async def _update_receive_result(self, session: AsyncSession, channel_code: str, result: ReceiveResult) -> None:
        """SmsLogServiceImpl#updateSmsReceiveResult：报文没有日志编号（或为 0）时按流水号找日志（selectOne，找不到时
        跳过）；按编号更新，日志不存在时不报错。receive_time 是渠道报文的墙上时间，按服务时区写入。"""
        log_id = result.log_id or 0
        if log_id == 0:
            if result.serial_no is None:
                return  # `api_serial_no = null` 匹配不到行
            found = await repository.select_log_by_serial_no(session, result.serial_no, channel_code)
            if found is None:
                return
            log_id = found["id"]
        values: dict[str, Any] = {
            "receive_status": RECEIVE_STATUS_SUCCESS if result.success else RECEIVE_STATUS_FAILURE
        }
        if result.receive_time is not None:
            values["receive_time"] = result.receive_time.replace(tzinfo=self._db.time_zone)
        if result.error_code is not None:
            values["api_receive_code"] = result.error_code
        if result.error_msg is not None:
            values["api_receive_msg"] = result.error_msg
        await repository.update_log_of_channel(session, log_id, channel_code, values, self._db.now())
