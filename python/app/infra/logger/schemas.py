"""API 访问日志、API 错误日志的响应 VO（ApiAccessLogRespVO、ApiErrorLogRespVO）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import RowMapping

from app.framework.web.result import RespModel


class ApiAccessLogRespVO(RespModel):
    id: int
    trace_id: str
    user_id: int
    user_type: int
    application_name: str
    request_method: str
    request_url: str
    request_params: str | None
    response_body: str | None
    user_ip: str
    user_agent: str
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
    trace_id: str
    user_id: int
    user_type: int
    application_name: str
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
    process_status: int
    process_time: datetime | None
    process_user_id: int | None
    create_time: datetime

    @classmethod
    def of(cls, row: RowMapping) -> ApiErrorLogRespVO:
        return cls(**{name: row[name] for name in cls.model_fields})
