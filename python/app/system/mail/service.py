"""邮箱账号、邮件模板、邮件日志与发送，对应 Java MailAccountServiceImpl、MailTemplateServiceImpl、MailLogServiceImpl、
MailSendServiceImpl（规则同 Go 参照 `system/mail/service.go`）。

三张表都忽略租户。Java 按编号缓存账号（Redis mail_account）、按编码缓存模板（Redis mail_template），修改、删除时清理；
这里每次查库（与 Go 参照相同），经接口的结果相同。发送在请求内完成校验并写日志，模板开启时写 INIT 日志后在后台投递
（Java 经 MQ 消费线程异步发送），回写 SUCCESS/FAILURE；后台发送不随请求取消，停止服务时有界地等待，超时的取消（日志
保持 INIT，与 Java 进程退出时一样）。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.enums import STATUS_ENABLE
from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.common.util.json import JsonValue, from_body, write_json
from app.framework.common.util.text import is_blank
from app.framework.db import Database, auto_id
from app.framework.web.params import TimeRange
from app.system.enums import (
    MAIL_ACCOUNT_NOT_EXISTS,
    MAIL_ACCOUNT_RELATE_TEMPLATE_EXISTS,
    MAIL_SEND_MAIL_NOT_EXISTS,
    MAIL_SEND_STATUS_FAILURE,
    MAIL_SEND_STATUS_IGNORE,
    MAIL_SEND_STATUS_INIT,
    MAIL_SEND_STATUS_SUCCESS,
    MAIL_SEND_TEMPLATE_PARAM_MISS,
    MAIL_TEMPLATE_CODE_EXISTS,
    MAIL_TEMPLATE_NOT_EXISTS,
)
from app.system.mail import repository, smtp
from app.system.mail.format import MailSet, format_mail_title, join_mails, parse_title_and_content_params
from app.system.mail.jsoup import format_html
from app.system.mail.schemas import MailAccountSaveReqVO, MailTemplateSaveReqVO
from app.system.notify.params import decode_params, encode_params, format_notify_template_content

logger = logging.getLogger(__name__)

# 停止服务时取消后台发送后，再等它们收尾的时间
STOP_GRACE_SECONDS = 1.0

# 按用户编号与类型取邮箱（MailSendServiceImpl#getUserMail）
UserMailLookup = Callable[[int, int], Awaitable[str | None]]


class MailTemplateParamsNullError(RuntimeError):
    """模板有参数而 templateParams 为 null，或模板的 params 列为 null：Java 遍历时空指针（系统异常）。"""


@dataclass(frozen=True)
class _Outgoing:
    """MailSendMessage：后台发送需要的内容。"""

    log_id: int
    account_id: int
    nickname: str | None
    title: str
    content: str
    to: list[str]
    cc: list[str]
    bcc: list[str]


def smtp_account_of(account: RowMapping) -> smtp.SmtpAccount:
    """MailSendServiceImpl#buildMailAccount 加上 Hutool 6.0.0-M22 MailAccount#defaultIfEmpty 的回退：用户名为
    StrUtil.isBlank 时用发件邮箱，主机为空白时用 `smtp.` 加发件邮箱第一个 `@` 之后的部分。"""
    mail: str = account["mail"]
    host: str = account["host"]
    username: str = account["username"]
    if is_blank(host):
        host = "smtp." + mail[mail.find("@") + 1 :]
    if is_blank(username):
        username = mail
    return smtp.SmtpAccount(
        host=host,
        port=account["port"],
        username=username,
        password=account["password"],
        ssl=bool(account["ssl_enable"]),
        starttls=bool(account["starttls_enable"]),
        timeout_millis=account["timeout"],
    )


def validate_template_params(template: RowMapping, params: dict[str, JsonValue] | None) -> None:
    """MailSendServiceImpl#validateTemplateParams：模板的每个参数名都要有非 null 的值。"""
    keys = decode_params(template["params"])
    if keys is None:
        raise MailTemplateParamsNullError(f"邮件模板 {template['id']} 的 params 为 null")
    for key in keys:
        if params is None:
            raise MailTemplateParamsNullError(f"邮件模板 {template['code']} 有参数，templateParams 为 null")
        # 历史数据里的 null 参数名：Map#get(null) 为 null，报「模板参数(null)缺失」
        if key is None or params.get(key) is None:
            raise ServiceException.of(MAIL_SEND_TEMPLATE_PARAM_MISS, "null" if key is None else key)


class MailService:
    def __init__(self, database: Database, smtp_options: smtp.SmtpOptions | None = None) -> None:
        self._db = database
        self._smtp_options = smtp_options or smtp.SmtpOptions()
        self._sending: set[asyncio.Task[None]] = set()

    # ========== 邮箱账号 ==========

    async def create_mail_account(self, operator: int | None, req: MailAccountSaveReqVO) -> int:
        """MailAccountServiceImpl#createMailAccount：BeanUtils 同名复制（含 id）。"""
        values = self._account_values(req) | auto_id(req.id)
        async with self._db.session() as session, session.begin():
            return await repository.insert_account(session, values, self._db.now(), operator)

    async def update_mail_account(self, operator: int | None, req: MailAccountSaveReqVO) -> None:
        """MailAccountServiceImpl#updateMailAccount：id 为 null 时查不到，报账号不存在。"""
        async with self._db.session() as session, session.begin():
            if req.id is None or await repository.select_account_by_id(session, req.id) is None:
                raise ServiceException.of(MAIL_ACCOUNT_NOT_EXISTS)
            await repository.update_account(session, req.id, self._account_values(req), self._db.now(), operator)

    @staticmethod
    def _account_values(req: MailAccountSaveReqVO) -> dict[str, Any]:
        return {
            "mail": req.mail,
            "username": req.username,
            "password": req.password,
            "host": req.host,
            "port": req.port,
            "ssl_enable": req.ssl_enable,
            "starttls_enable": req.starttls_enable,
            "timeout": req.timeout,
        }

    async def delete_mail_account(self, operator: int | None, account_id: int) -> None:
        """MailAccountServiceImpl#deleteMailAccount：先校验存在，再校验没有模板使用该账号。"""
        async with self._db.session() as session, session.begin():
            if await repository.select_account_by_id(session, account_id) is None:
                raise ServiceException.of(MAIL_ACCOUNT_NOT_EXISTS)
            if await repository.count_template_by_account_id(session, account_id) > 0:
                raise ServiceException.of(MAIL_ACCOUNT_RELATE_TEMPLATE_EXISTS)
            await repository.delete_accounts(session, [account_id], self._db.now(), operator)

    async def delete_mail_account_list(self, operator: int | None, ids: Sequence[int]) -> None:
        """MailAccountServiceImpl#deleteMailAccountList：不校验存在，逐个校验没有模板使用，空集合不删；null 成员匹配
        不到行。"""
        async with self._db.session() as session, session.begin():
            for account_id in ids:
                if await repository.count_template_by_account_id(session, account_id) > 0:
                    raise ServiceException.of(MAIL_ACCOUNT_RELATE_TEMPLATE_EXISTS)
            await repository.delete_accounts(session, ids, self._db.now(), operator)

    async def get_mail_account(self, account_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_account_by_id(session, account_id)

    async def get_mail_account_list(self) -> list[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_account_list(session)

    async def get_mail_account_page(
        self, page: PageParam, mail: str | None, username: str | None
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_account_page(session, page, mail, username)

    # ========== 邮件模板 ==========

    async def create_mail_template(self, operator: int | None, req: MailTemplateSaveReqVO) -> int:
        """MailTemplateServiceImpl#createMailTemplate：编码唯一，不校验账号是否存在。"""
        assert req.code is not None
        values = self._template_values(req) | auto_id(req.id)
        async with self._db.session() as session, session.begin():
            await self._validate_code_unique(session, None, req.code)
            return await repository.insert_template(session, values, self._db.now(), operator)

    async def update_mail_template(self, operator: int | None, req: MailTemplateSaveReqVO) -> None:
        """MailTemplateServiceImpl#updateMailTemplate：校验存在 → 编码唯一；nickname、remark 为 null 时不写。"""
        assert req.code is not None
        async with self._db.session() as session, session.begin():
            if req.id is None or await repository.select_template_by_id(session, req.id) is None:
                raise ServiceException.of(MAIL_TEMPLATE_NOT_EXISTS)
            await self._validate_code_unique(session, req.id, req.code)
            values = {key: value for key, value in self._template_values(req).items() if value is not None}
            await repository.update_template(session, req.id, values, self._db.now(), operator)

    @staticmethod
    def _template_values(req: MailTemplateSaveReqVO) -> dict[str, Any]:
        """其余字段都已校验非 null；只有 nickname、remark 可能为 null（创建时照写 null）。"""
        assert req.title is not None and req.content is not None
        return {
            "name": req.name,
            "code": req.code,
            "account_id": req.account_id,
            "nickname": req.nickname,
            "title": req.title,
            "content": req.content,
            "params": encode_params(parse_title_and_content_params(req.title, req.content)),
            "status": req.status,
            "remark": req.remark,
        }

    @staticmethod
    async def _validate_code_unique(session: AsyncSession, template_id: int | None, code: str) -> None:
        """MailTemplateServiceImpl#validateCodeUnique（selectByCode 为 selectOne，多行时按系统异常）。"""
        found = await repository.select_template_by_code(session, code)
        if found is not None and (template_id is None or found["id"] != template_id):
            raise ServiceException.of(MAIL_TEMPLATE_CODE_EXISTS, code)

    async def delete_mail_template(self, operator: int | None, template_id: int) -> None:
        async with self._db.session() as session, session.begin():
            if await repository.select_template_by_id(session, template_id) is None:
                raise ServiceException.of(MAIL_TEMPLATE_NOT_EXISTS)
            await repository.delete_templates(session, [template_id], self._db.now(), operator)

    async def delete_mail_template_list(self, operator: int | None, ids: Sequence[int]) -> None:
        """MailTemplateServiceImpl#deleteMailTemplateList：不校验存在，空集合不删。"""
        async with self._db.session() as session, session.begin():
            await repository.delete_templates(session, ids, self._db.now(), operator)

    async def get_mail_template(self, template_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_template_by_id(session, template_id)

    async def get_mail_template_page(
        self,
        page: PageParam,
        *,
        status: int | None,
        code: str | None,
        name: str | None,
        account_id: int | None,
        create_time: TimeRange,
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_template_page(
                session, page, status=status, code=code, name=name, account_id=account_id, create_time=create_time
            )

    async def get_mail_template_list_by_status(self, status: int) -> list[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_template_list_by_status(session, status)

    # ========== 邮件日志 ==========

    async def get_mail_log(self, log_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_log_by_id(session, log_id)

    async def get_mail_log_page(
        self,
        page: PageParam,
        *,
        user_id: int | None,
        user_type: int | None,
        to_mail: str | None,
        account_id: int | None,
        template_id: int | None,
        send_status: int | None,
        send_time: TimeRange,
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_log_page(
                session,
                page,
                user_id=user_id,
                user_type=user_type,
                to_mail=to_mail,
                account_id=account_id,
                template_id=template_id,
                send_status=send_status,
                send_time=send_time,
            )

    # ========== 发送 ==========

    async def send_single_mail(
        self,
        operator: int | None,
        *,
        to_mails: list[str | None] | None,
        cc_mails: list[str | None] | None,
        bcc_mails: list[str | None] | None,
        user_id: int | None,
        user_type: int | None,
        lookup: UserMailLookup | None,
        template_code: str,
        template_params: dict[str, Any] | None,
    ) -> int:
        """MailSendServiceImpl#sendSingleMail：模板 → 账号 → 参数；用户自己的邮箱（合法时）排在收件人最前，非法邮箱按
        Hutool Validator.isEmail 丢弃并去重；没有收件人时报 1_002_025_001。模板开启时写 INIT 日志并在后台发送，否则写
        IGNORE 日志不发送。日志的 template_title 是模板原标题，正文是替换参数并经 Jsoup 处理后的 HTML。"""
        params = None if template_params is None else from_body(template_params)
        assert params is None or isinstance(params, dict)
        async with self._db.session() as session:
            template = await repository.select_template_by_code(session, template_code)
            if template is None:
                raise ServiceException.of(MAIL_TEMPLATE_NOT_EXISTS)
            account = await repository.select_account_by_id(session, template["account_id"])
        if account is None:
            raise ServiceException.of(MAIL_ACCOUNT_NOT_EXISTS)
        validate_template_params(template, params)
        user_mail = None
        if user_id is not None and user_type is not None and lookup is not None:
            user_mail = await lookup(user_id, user_type)
        to, cc, bcc = MailSet(), MailSet(), MailSet()
        to.add(user_mail)
        to.add_all(to_mails)
        cc.add_all(cc_mails)
        bcc.add_all(bcc_mails)
        if not to.items:
            raise ServiceException.of(MAIL_SEND_MAIL_NOT_EXISTS)
        is_send = template["status"] == STATUS_ENABLE
        title = format_mail_title(template["title"], params)
        content = format_html(format_notify_template_content(template["content"], params))
        values: dict[str, Any] = {
            "user_id": user_id,
            "user_type": user_type,
            "to_mails": join_mails(to.items),
            "cc_mails": join_mails(cc.items),
            "bcc_mails": join_mails(bcc.items),
            "account_id": account["id"],
            "from_mail": account["mail"],
            "template_id": template["id"],
            "template_code": template["code"],
            "template_nickname": template["nickname"],
            "template_title": template["title"],
            "template_content": content,
            "send_status": MAIL_SEND_STATUS_INIT if is_send else MAIL_SEND_STATUS_IGNORE,
        }
        # templateParams 为 null 时不写该列（NOT_NULL 字段策略），由数据库报 template_params 没有默认值
        if params is not None:
            values["template_params"] = write_json(params)
        async with self._db.session() as session, session.begin():
            log_id = await repository.insert_log(session, values, self._db.now(), operator)
        if is_send:
            message = _Outgoing(
                log_id=log_id,
                account_id=account["id"],
                nickname=template["nickname"],
                title=title,
                content=content,
                to=to.items,
                cc=cc.items,
                bcc=bcc.items,
            )
            self._background(log_id, self._do_send_mail(operator, message))
        return log_id

    def _background(self, log_id: int, send: Coroutine[Any, Any, None]) -> None:
        """在后台执行一次发送：不随请求取消（独立任务、保留强引用），停止服务时由 drain 取消；异常只记日志，邮件日志
        保持当时的状态。"""
        task = asyncio.create_task(self._guarded(log_id, send))
        self._sending.add(task)
        task.add_done_callback(self._sending.discard)

    @staticmethod
    async def _guarded(log_id: int, send: Coroutine[Any, Any, None]) -> None:
        try:
            await send
        except asyncio.CancelledError:
            logger.warning("停止服务，邮件发送中断，日志保持 INIT", extra={"logId": log_id})
            raise
        except Exception as error:
            logger.error("后台发送邮件异常", extra={"logId": log_id}, exc_info=error)

    @property
    def sending_count(self) -> int:
        return len(self._sending)

    async def drain(self, limit_seconds: float) -> bool:
        """停止服务时等待进行中的后台发送，最多 limit_seconds 秒；到时取消仍在进行的发送（关闭 SMTP 连接，日志保持
        INIT），再最多等 STOP_GRACE_SECONDS 让它们退出，返回 False。"""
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

    async def _do_send_mail(self, operator: int | None, message: _Outgoing) -> None:
        """MailSendServiceImpl#doSendMail：重新读取账号（读不到时 Java 在 try 之外抛出，日志停在 INIT）；发送成功写
        SUCCESS 与 Message-ID，失败写 FAILURE 与固定格式的原因。"""
        account = await self.get_mail_account(message.account_id)
        if account is None:
            logger.error("发送邮件失败：邮箱账号不存在", extra={"logId": message.log_id})
            return
        envelope = smtp.Envelope(
            from_name=message.nickname or "",
            from_addr=account["mail"],
            to=message.to,
            cc=message.cc,
            bcc=message.bcc,
            subject=message.title,
            html=message.content,
            date=datetime.now().astimezone(),
        )
        values: dict[str, Any]
        try:
            message_id = await smtp.send(self._smtp_options, smtp_account_of(account), envelope)
        except smtp.SendError as error:
            logger.warning("发送邮件失败", extra={"logId": message.log_id, "reason": str(error)})
            values = {"send_status": MAIL_SEND_STATUS_FAILURE, "send_exception": str(error)}
        else:
            values = {"send_status": MAIL_SEND_STATUS_SUCCESS, "send_message_id": message_id}
        # 已经发出的邮件照常写结果，不随停止服务取消
        write = asyncio.ensure_future(self._write_result(operator, message.log_id, values))
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            await asyncio.wait({write}, timeout=STOP_GRACE_SECONDS)
            raise

    async def _write_result(self, operator: int | None, log_id: int, values: dict[str, Any]) -> None:
        now = self._db.now()
        async with self._db.session() as session, session.begin():
            await repository.update_log(session, log_id, {**values, "send_time": now}, now, operator)
