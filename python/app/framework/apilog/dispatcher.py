"""API 访问日志与错误日志的记录与异步写入，对应 Java ApiAccessLogFilter、GlobalExceptionHandler#createExceptionLog
组装的 DTO 与 ApiAccessLogCommonApi、ApiErrorLogCommonApi 的 @Async 写入。写入由 infra 实现 `ApiLogWriter`，
`app/assembly.py` 装配；写入失败只记日志，不影响请求。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

from app.framework.apilog.params import max_length

logger = logging.getLogger(__name__)

# spring.application.name
APPLICATION_NAME = "yudao-server"

# 服务层截断的长度（ApiAccessLogDO、ApiErrorLogDO 的 REQUEST_PARAMS_MAX_LENGTH、RESULT_MSG_MAX_LENGTH），按 UTF-16 码元
REQUEST_PARAMS_MAX_LENGTH = 8000
RESULT_MSG_MAX_LENGTH = 512

# 不截断的列的宽度（varchar 按字符，text 按字节）。超出部分有非空白字符时写库失败、这条丢失（与 Java 一致）；只有
# 空白时 MySQL 截掉并告警、照常写入。入队前换成落库结果相同的有界值，排队的记录不持有请求头里的大段原文。
_REQUEST_METHOD_WIDTH = 16
_REQUEST_URL_WIDTH = 255
_USER_IP_WIDTH = 50
_USER_AGENT_WIDTH = 512
_EXCEPTION_NAME_WIDTH = 128
_LOCATION_WIDTH = 512
_TEXT_COLUMN_BYTES = 65535

_WORKERS = 8
_QUEUE_SIZE = 10_000


@dataclass(frozen=True, slots=True)
class AccessLog:
    """infra_api_access_log 的一行（ApiAccessLogCreateReqDTO）。"""

    user_id: int
    user_type: int
    request_method: str
    request_url: str
    # None 时不写（@ApiAccessLog(requestEnable = false)），列为 NULL
    request_params: str | None
    user_ip: str
    user_agent: str
    # 没有匹配到处理器时为 None（列为 NULL 与默认值 0）
    operate_module: str | None
    operate_name: str | None
    operate_type: int | None
    begin_time: datetime
    end_time: datetime
    duration: int
    result_code: int
    result_msg: str
    # 请求的租户编号（与路由是否忽略租户无关），没有时为 0（列默认值）
    tenant_id: int
    trace_id: str = ""
    application_name: str = APPLICATION_NAME

    def bounded(self) -> AccessLog:
        """入队前完成 ApiAccessLogServiceImpl#createApiAccessLog 的截断（request_params 8000、result_msg 512），其余列
        换成落库结果相同的有界值。"""
        return replace(
            self,
            request_params=None
            if self.request_params is None
            else max_length(self.request_params, REQUEST_PARAMS_MAX_LENGTH),
            result_msg=max_length(self.result_msg, RESULT_MSG_MAX_LENGTH),
            request_method=bound_chars(self.request_method, _REQUEST_METHOD_WIDTH),
            request_url=bound_chars(self.request_url, _REQUEST_URL_WIDTH),
            user_ip=bound_chars(self.user_ip, _USER_IP_WIDTH),
            user_agent=bound_chars(self.user_agent, _USER_AGENT_WIDTH),
        )


@dataclass(frozen=True, slots=True)
class ErrorLog:
    """infra_api_error_log 的一行（ApiErrorLogCreateReqDTO）。"""

    user_id: int
    user_type: int
    request_method: str
    request_url: str
    request_params: str
    user_ip: str
    user_agent: str
    exception_time: datetime
    exception_name: str
    exception_message: str
    exception_root_cause_message: str
    exception_stack_trace: str
    exception_class_name: str
    exception_file_name: str
    exception_method_name: str
    exception_line_number: int
    # 发生异常时的登录用户（写 creator、updater），匿名时为 None
    operator: int | None
    tenant_id: int
    trace_id: str = ""
    application_name: str = APPLICATION_NAME

    def bounded(self) -> ErrorLog:
        """入队前完成 ApiErrorLogServiceImpl#createApiErrorLog 的截断（request_params 8000），其余列换成落库结果相同的
        有界值。栈已在生成时截到 3000 个字符。"""
        return replace(
            self,
            request_params=max_length(self.request_params, REQUEST_PARAMS_MAX_LENGTH),
            request_method=bound_chars(self.request_method, _REQUEST_METHOD_WIDTH),
            request_url=bound_chars(self.request_url, _REQUEST_URL_WIDTH),
            user_ip=bound_chars(self.user_ip, _USER_IP_WIDTH),
            user_agent=bound_chars(self.user_agent, _USER_AGENT_WIDTH),
            exception_name=bound_chars(self.exception_name, _EXCEPTION_NAME_WIDTH),
            exception_class_name=bound_chars(self.exception_class_name, _LOCATION_WIDTH),
            exception_file_name=bound_chars(self.exception_file_name, _LOCATION_WIDTH),
            exception_method_name=bound_chars(self.exception_method_name, _LOCATION_WIDTH),
            exception_message=bound_bytes(self.exception_message, _TEXT_COLUMN_BYTES),
            exception_root_cause_message=bound_bytes(self.exception_root_cause_message, _TEXT_COLUMN_BYTES),
        )


def _mysql_space(ch: str) -> bool:
    """MySQL strict 模式下超宽部分可以截掉（只告警）的字符：空格与 \\t\\n\\v\\f\\r（Go 参照在 MySQL 8.4.13 上逐个
    核对过 0x01–0x7F）。"""
    return ch == " " or "\t" <= ch <= "\r"


def _keep_overflow(prefix: str, rest: str) -> str:
    """超出列宽的部分只有空白时返回前缀，否则返回前缀加超出部分的第一个非空白字符（仍然超宽，写库被拒）。"""
    for ch in rest:
        if not _mysql_space(ch):
            return prefix + ch
    return prefix


def bound_chars(text: str, width: int) -> str:
    """按 MySQL varchar（按字符计）的写入结果换成有界值：不超过 width 个字符时原样，否则见 _keep_overflow。"""
    if len(text) <= width:
        return text
    return _keep_overflow(text[:width], text[width:])


def bound_bytes(text: str, limit: int) -> str:
    """按 MySQL text（按 UTF-8 字节计）的写入结果换成有界值：前缀取不超过 limit 字节的完整字符，其余同 bound_chars。"""
    encoded = text.encode("utf-8", "surrogatepass")
    if len(encoded) <= limit:
        return text
    end = limit
    while end > 0 and (encoded[end] & 0xC0) == 0x80:
        end -= 1
    prefix = encoded[:end].decode("utf-8", "surrogatepass")
    return _keep_overflow(prefix, text[len(prefix) :])


class ApiLogWriter(Protocol):
    """写入日志，由 infra 的 API 日志服务实现。收到的记录已在入队前截断，原样写入。"""

    async def create_api_access_log(self, log: AccessLog) -> None: ...

    async def create_api_error_log(self, log: ErrorLog) -> None: ...


class ApiLogDispatcher:
    """在请求之外写日志：有界队列加固定数量的写入任务。Java 用 Spring 默认的异步线程池（8 个核心线程、无界队列）；
    这里队列满时丢弃并记一条警告，避免日志写入拖垮请求（与 Go 参照相同）。写入任务在第一次提交时于当前事件循环
    上启动。"""

    def __init__(self, writer: ApiLogWriter) -> None:
        self._writer = writer
        self._queue: asyncio.Queue[Callable[[], Awaitable[None]]] | None = None
        self._workers: list[asyncio.Task[None]] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closed = False

    def _ensure_started(self) -> asyncio.Queue[Callable[[], Awaitable[None]]]:
        loop = asyncio.get_running_loop()
        if self._queue is None or self._loop is not loop:
            self._loop = loop
            self._queue = asyncio.Queue(_QUEUE_SIZE)
            self._workers = [loop.create_task(self._run(self._queue)) for _ in range(_WORKERS)]
        return self._queue

    @staticmethod
    async def _run(queue: asyncio.Queue[Callable[[], Awaitable[None]]]) -> None:
        while True:
            task = await queue.get()
            try:
                await task()
            finally:
                queue.task_done()

    def _submit(self, kind: str, method: str, url: str, task: Callable[[], Awaitable[None]]) -> None:
        if self._closed:
            return
        try:
            self._ensure_started().put_nowait(task)
        except asyncio.QueueFull:
            logger.warning("API 日志写入队列已满，丢弃一条", extra={"kind": kind, "method": method, "path": url})

    def submit_access(self, log: AccessLog) -> None:
        """异步写访问日志（ApiAccessLogCommonApi#createApiAccessLogAsync）：入队的是已截断的记录。"""
        bounded = log.bounded()

        async def write() -> None:
            try:
                await self._writer.create_api_access_log(bounded)
            except Exception as error:
                logger.error(
                    "写入 API 访问日志失败",
                    extra={"method": bounded.request_method, "path": bounded.request_url, "errorType": _name(error)},
                )

        self._submit("access", bounded.request_method, bounded.request_url, write)

    def submit_error(self, log: ErrorLog) -> None:
        """异步写错误日志（ApiErrorLogCommonApi#createApiErrorLogAsync）：入队的是已截断的记录。"""
        bounded = log.bounded()

        async def write() -> None:
            try:
                await self._writer.create_api_error_log(bounded)
            except Exception as error:
                logger.error(
                    "写入 API 错误日志失败",
                    extra={"method": bounded.request_method, "path": bounded.request_url, "errorType": _name(error)},
                )

        self._submit("error", bounded.request_method, bounded.request_url, write)

    async def drain(self) -> None:
        """等当前队列里的日志写完（测试与停机用）。"""
        if self._queue is not None and self._loop is asyncio.get_running_loop():
            await self._queue.join()

    async def close(self, wait_seconds: float) -> None:
        """停止接收新日志，有界地等队列写完，再取消写入任务。"""
        self._closed = True
        if self._queue is None or self._loop is not asyncio.get_running_loop():
            return
        try:
            async with asyncio.timeout(wait_seconds):
                await self._queue.join()
        except TimeoutError:
            logger.warning("停止时 API 日志没有写完", extra={"pending": self._queue.qsize()})
        for worker in self._workers:
            worker.cancel()
        for worker in self._workers:
            with contextlib.suppress(asyncio.CancelledError):
                await worker


def _name(error: BaseException) -> str:
    # 驱动异常的信息可能带 SQL 参数（请求参数、令牌），日志只记类型
    return type(error).__name__
