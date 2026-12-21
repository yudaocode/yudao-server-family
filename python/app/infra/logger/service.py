"""API 访问日志与 API 错误日志，对应 Java ApiAccessLogServiceImpl、ApiErrorLogServiceImpl。

两张表的实体继承 BaseDO、没有 @TenantIgnore：读写都按租户。写入时的租户由 framework/web 按 Java 的租户上下文算好
（请求有租户编号时为该租户，与路由是否忽略租户无关；没有租户时为 0）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import RowMapping, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.apilog.dispatcher import AccessLog, ErrorLog
from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    Database,
    audit_values,
    between_if_present,
    eq_if_present,
    first_mapping,
    insert_returning_id,
    like_if_present,
    not_deleted,
    paginate,
)
from app.framework.tenant import TenantScope
from app.framework.web.params import TimeRange
from app.infra.enums import API_ERROR_LOG_NOT_FOUND, API_ERROR_LOG_PROCESS_INIT, API_ERROR_LOG_PROCESSED
from app.infra.models.tables import api_access_log, api_error_log


class ApiLogService:
    """同时实现 framework.apilog.ApiLogWriter。"""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def create_api_access_log(self, log: AccessLog) -> None:
        """ApiAccessLogServiceImpl#createApiAccessLog：request_params 截到 8000、result_msg 截到 512 已在入队前完成，
        其它列不截断（超出列宽时写库失败、这条丢失，与 Java 一致）。creator、updater 写 NULL（Java 在 Spring Security
        外层提交，登录用户已清空，填充字段照常进 INSERT，Java 9be291b8 实跑同为 NULL）。"""
        values: dict[str, Any] = {
            "trace_id": log.trace_id,
            "user_id": log.user_id,
            "user_type": log.user_type,
            "application_name": log.application_name,
            "request_method": log.request_method,
            "request_url": log.request_url,
            "request_params": log.request_params,
            "user_ip": log.user_ip,
            "user_agent": log.user_agent,
            "operate_module": log.operate_module,
            "operate_name": log.operate_name,
            "begin_time": log.begin_time,
            "end_time": log.end_time,
            "duration": log.duration,
            "result_code": log.result_code,
            "result_msg": log.result_msg,
            "tenant_id": log.tenant_id,
            **audit_values(self._db.now(), None, insert=True),
        }
        if log.operate_type is not None:
            values["operate_type"] = log.operate_type
        async with self._db.session() as session, session.begin():
            await insert_returning_id(session, insert(api_access_log).values(values))

    async def create_api_error_log(self, log: ErrorLog) -> None:
        """ApiErrorLogServiceImpl#createApiErrorLog：处理状态为未处理（request_params 已在入队前截到 8000）；creator、
        updater 写发生异常时的登录用户。"""
        values: dict[str, Any] = {
            "trace_id": log.trace_id,
            "user_id": log.user_id,
            "user_type": log.user_type,
            "application_name": log.application_name,
            "request_method": log.request_method,
            "request_url": log.request_url,
            "request_params": log.request_params,
            "user_ip": log.user_ip,
            "user_agent": log.user_agent,
            "exception_time": log.exception_time,
            "exception_name": log.exception_name,
            "exception_message": log.exception_message,
            "exception_root_cause_message": log.exception_root_cause_message,
            "exception_stack_trace": log.exception_stack_trace,
            "exception_class_name": log.exception_class_name,
            "exception_file_name": log.exception_file_name,
            "exception_method_name": log.exception_method_name,
            "exception_line_number": log.exception_line_number,
            "process_status": API_ERROR_LOG_PROCESS_INIT,
            "tenant_id": log.tenant_id,
            **audit_values(self._db.now(), log.operator, insert=True),
        }
        async with self._db.session() as session, session.begin():
            await insert_returning_id(session, insert(api_error_log).values(values))

    async def get_api_access_log(self, scope: TenantScope, log_id: int) -> RowMapping | None:
        stmt = select(api_access_log).where(
            scope.where(api_access_log), not_deleted(api_access_log), api_access_log.c.id == log_id
        )
        async with self._db.session() as session:
            return await first_mapping(session, stmt.limit(1))

    async def get_api_access_log_page(
        self,
        scope: TenantScope,
        page: PageParam,
        *,
        user_id: int | None,
        user_type: int | None,
        application_name: str | None,
        request_url: str | None,
        begin_time: TimeRange,
        duration: int | None,
        result_code: int | None,
    ) -> PageResult[RowMapping]:
        """ApiAccessLogMapper#selectPage：duration 为 `>=`，按编号倒序。"""
        table = api_access_log
        stmt = select(table).where(
            scope.where(table),
            not_deleted(table),
            eq_if_present(table.c.user_id, user_id),
            eq_if_present(table.c.user_type, user_type),
            eq_if_present(table.c.application_name, application_name),
            like_if_present(table.c.request_url, request_url),
            between_if_present(table.c.begin_time, *begin_time),
        )
        if duration is not None:
            stmt = stmt.where(table.c.duration >= duration)
        stmt = stmt.where(eq_if_present(table.c.result_code, result_code))
        async with self._db.session() as session:
            return await paginate(session, stmt, [table.c.id.desc()], page)

    async def get_api_error_log(self, scope: TenantScope, log_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await self._find_error_log(session, scope, log_id)

    @staticmethod
    async def _find_error_log(session: AsyncSession, scope: TenantScope, log_id: int) -> RowMapping | None:
        stmt = select(api_error_log).where(
            scope.where(api_error_log), not_deleted(api_error_log), api_error_log.c.id == log_id
        )
        return await first_mapping(session, stmt.limit(1))

    async def get_api_error_log_page(
        self,
        scope: TenantScope,
        page: PageParam,
        *,
        user_id: int | None,
        user_type: int | None,
        application_name: str | None,
        request_url: str | None,
        exception_time: TimeRange,
        process_status: int | None,
    ) -> PageResult[RowMapping]:
        """ApiErrorLogMapper#selectPage：按编号倒序。"""
        table = api_error_log
        stmt = select(table).where(
            scope.where(table),
            not_deleted(table),
            eq_if_present(table.c.user_id, user_id),
            eq_if_present(table.c.user_type, user_type),
            eq_if_present(table.c.application_name, application_name),
            like_if_present(table.c.request_url, request_url),
            between_if_present(table.c.exception_time, *exception_time),
            eq_if_present(table.c.process_status, process_status),
        )
        async with self._db.session() as session:
            return await paginate(session, stmt, [table.c.id.desc()], page)

    async def update_api_error_log_process(
        self, scope: TenantScope, log_id: int, process_status: int, operator: int | None
    ) -> None:
        """ApiErrorLogServiceImpl#updateApiErrorLogProcess：只有未处理的日志能标记，处理状态的取值不校验；与 Java 一样
        先查再按编号更新，不加锁。"""
        async with self._db.session() as session, session.begin():
            row = await self._find_error_log(session, scope, log_id)
            if row is None:
                raise ServiceException.of(API_ERROR_LOG_NOT_FOUND)
            if row["process_status"] != API_ERROR_LOG_PROCESS_INIT:
                raise ServiceException.of(API_ERROR_LOG_PROCESSED)
            now = self._db.now()
            values: dict[str, Any] = {
                "process_status": process_status,
                "process_time": now,
                **audit_values(now, operator, insert=False),
            }
            if operator is not None:
                values["process_user_id"] = operator
            await session.execute(
                update(api_error_log)
                .where(scope.where(api_error_log), not_deleted(api_error_log), api_error_log.c.id == log_id)
                .values(values)
            )
