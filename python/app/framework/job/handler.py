"""任务处理器、执行日志写入与任务定义的接口，对应 Java JobHandler、JobLogFrameworkService 与 Quartz 的 JobDataMap。

framework 不依赖业务模块：处理器由 system、infra 实现并登记到调度器，执行日志由 infra 实现（写 infra_job_log）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.framework.common.exception.safe_exception import cause_chain, safe_message


class JobHandler(Protocol):
    """任务处理器（Java JobHandler）。`name` 是 Java 的 Bean 名（infra_job.handler_name）。

    `execute` 返回的结果写进执行日志；返回 None 时不写（Java updateById 跳过 null，列保持默认的空串）。
    抛出的异常按失败处理，日志的结果取根因（`root_cause_message`）。
    """

    @property
    def name(self) -> str: ...

    async def execute(self, param: str | None) -> str | None: ...


class JobLogWriter(Protocol):
    """执行日志的写入（Java JobLogFrameworkService，由 infra 实现）。"""

    async def create_job_log(
        self, job_id: int, begin_time: datetime, handler_name: str, handler_param: str | None, execute_index: int
    ) -> int: ...

    async def update_job_log_result(
        self, log_id: int, end_time: datetime, duration: int, success: bool, result: str | None
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class JobDefinition:
    """调度用到的任务定义（infra_job 的一行）。retry_interval 的单位是毫秒。"""

    id: int
    handler_name: str
    handler_param: str | None
    cron_expression: str
    retry_count: int
    retry_interval: int


class NoSuchBeanDefinitionException(Exception):
    """处理器没有登记：对应 Spring `applicationContext.getBean` 的 NoSuchBeanDefinitionException。"""

    def __init__(self, handler_name: str) -> None:
        super().__init__(f"No bean named '{handler_name}' available")


def root_cause_message(error: BaseException) -> str:
    """执行日志的失败结果：Java `ExceptionUtil#getRootCauseMessage` 是根因异常的「类简称: 消息」，这里取原因链
    （`cause_chain`）的最内层，写成「类名: 受控摘要」，与 API 错误日志的根因文案同一投影（异常文本里的凭据、数据值
    会被屏蔽，python/AGENTS.md 第 13 节）。处理器未登记的文案是固定格式，其中的处理器名来自 infra_job 自身，不屏蔽。"""
    root = cause_chain(error)[-1]
    if isinstance(root, NoSuchBeanDefinitionException):
        return f"NoSuchBeanDefinitionException: {root}"
    return safe_message(root)
