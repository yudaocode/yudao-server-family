"""API 访问日志、API 错误日志的响应 VO（ApiAccessLogRespVO、ApiErrorLogRespVO）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import RowMapping

from app.framework.web.result import RespModel


class ApiAccessLogRespVO(RespModel):
    id: int
    trace_id: str | None
    user_id: int
    user_type: int
    application_name: str | None
    request_method: str | None
    request_url: str | None
    request_params: str | None
    response_body: str | None
    user_ip: str | None
    user_agent: str | None
    operate_module: str | None
    operate_name: str | None
    operate_type: int | None
    begin_time: datetime
    end_time: datetime
    duration: int
    result_code: int
    result_msg: str | None
    create_time: datetime

    @classmethod
    def of(cls, row: RowMapping) -> ApiAccessLogRespVO:
        return cls(**{name: row[name] for name in cls.model_fields})


class ApiErrorLogRespVO(RespModel):
    """processUserId 在 Java VO 里是 Integer。"""

    id: int
    trace_id: str | None
    user_id: int
    user_type: int
    application_name: str | None
    request_method: str | None
    request_url: str | None
    request_params: str | None
    user_ip: str | None
    user_agent: str | None
    exception_time: datetime
    exception_name: str | None
    exception_message: str | None
    exception_root_cause_message: str | None
    exception_stack_trace: str | None
    exception_class_name: str | None
    exception_file_name: str | None
    exception_method_name: str | None
    exception_line_number: int
    process_status: int
    process_time: datetime | None
    process_user_id: int | None
    create_time: datetime

    @classmethod
    def of(cls, row: RowMapping) -> ApiErrorLogRespVO:
        return cls(**{name: row[name] for name in cls.model_fields})
