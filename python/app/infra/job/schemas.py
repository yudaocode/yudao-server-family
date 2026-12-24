"""定时任务的请求与响应 VO，对应 Java JobSaveReqVO、JobRespVO（9be291b8）。"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from sqlalchemy import RowMapping

from app.framework.web.request import Int32, Int64, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import NotEmpty, NotNull


class JobSaveReqVO(ReqModel):
    """管理后台 - 定时任务创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotEmpty("任务名称不能为空")] = None
    handler_name: Annotated[str | None, NotEmpty("处理器的名字不能为空")] = None
    handler_param: str | None = None
    cron_expression: Annotated[str | None, NotEmpty("CRON 表达式不能为空")] = None
    retry_count: Annotated[int | None, Int32, NotNull("重试次数不能为空")] = None
    retry_interval: Annotated[int | None, Int32, NotNull("重试间隔不能为空")] = None
    monitor_timeout: Annotated[int | None, Int32] = None


class JobRespVO(RespModel):
    """管理后台 - 定时任务 Response VO。"""

    id: int
    name: str | None
    status: int
    handler_name: str | None
    handler_param: str | None
    cron_expression: str | None
    retry_count: int
    retry_interval: int
    monitor_timeout: int
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> JobRespVO:
        return cls(
            id=row["id"],
            name=row["name"],
            status=row["status"],
            handler_name=row["handler_name"],
            handler_param=row["handler_param"],
            cron_expression=row["cron_expression"],
            retry_count=row["retry_count"],
            retry_interval=row["retry_interval"],
            monitor_timeout=row["monitor_timeout"],
            create_time=row["create_time"],
        )
