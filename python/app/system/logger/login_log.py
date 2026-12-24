"""登录日志：写入、分页、详情与导出，对应 Java LoginLogServiceImpl、LoginLogController。

失败、登出日志各自立即提交，后续步骤失败也保留（与 Java 一致）；登录成功日志与更新登录信息、签发令牌在同一事务里
提交，签发失败时不留成功日志（见 auth.service）。trace_id 为空串（没有接入链路追踪，
与 Java 未挂 SkyWalking 时一致）。账号、IP、User-Agent 按原值写入，超出列宽由数据库报错。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, RowMapping, insert, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import (
    Database,
    audit_values,
    between_if_present,
    first_mapping,
    insert_returning_id,
    like_if_present,
    not_deleted,
    paginate,
)
from app.framework.dict import DictApi, Dicts
from app.framework.excel import Sheet, date_time, dict_cell, export_page, long, text, write
from app.framework.security import require_permission
from app.framework.tenant import TenantScope
from app.framework.web.params import QueryBinder, TimeRange, required_long
from app.framework.web.request import Params
from app.framework.web.result import RespModel, success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import tenant_scope
from app.system.enums import DICT_TYPE_LOGIN_RESULT, DICT_TYPE_LOGIN_TYPE, LOGIN_RESULT_SUCCESS
from app.system.models.tables import login_log


@dataclass(frozen=True, slots=True)
class LoginLogCreateReq:
    """LoginLogCreateReqDTO。operator 为当前请求的登录用户（写 creator、updater），匿名请求为 None。"""

    log_type: int
    user_id: int | None
    user_type: int
    username: str
    result: int
    user_ip: str
    user_agent: str
    operator: int | None


class LoginLogRespVO(RespModel):
    id: int
    log_type: int
    user_id: int | None
    user_type: int
    trace_id: str | None
    username: str | None
    result: int
    user_ip: str | None
    user_agent: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> LoginLogRespVO:
        return cls(
            id=row["id"],
            log_type=row["log_type"],
            user_id=row["user_id"],
            user_type=row["user_type"],
            trace_id=row["trace_id"],
            username=row["username"],
            result=row["result"],
            user_ip=row["user_ip"],
            user_agent=row["user_agent"],
            create_time=row["create_time"],
        )


def _status_condition(status: bool | None) -> ColumnElement[bool]:
    """LoginLogMapper#selectPage：status 为 true 时只要成功（result = 0），false 时只要失败（result > 0）。"""
    if status is True:
        return login_log.c.result == LOGIN_RESULT_SUCCESS
    if status is False:
        return login_log.c.result > LOGIN_RESULT_SUCCESS
    return true()


class LoginLogService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def get_login_log(self, scope: TenantScope, log_id: int) -> RowMapping | None:
        """LoginLogServiceImpl#getLoginLog（selectById，按租户、逻辑删除过滤）。"""
        stmt = select(login_log).where(scope.where(login_log), not_deleted(login_log), login_log.c.id == log_id)
        async with self._db.session() as session:
            return await first_mapping(session, stmt.limit(1))

    async def get_login_log_page(
        self,
        scope: TenantScope,
        page: PageParam,
        user_ip: str | None,
        username: str | None,
        status: bool | None,
        create_time: TimeRange,
    ) -> PageResult[LoginLogRespVO]:
        """LoginLogMapper#selectPage：likeIfPresent userIp、username，betweenIfPresent createTime，status 见
        `_status_condition`，id 倒序。"""
        stmt = select(login_log).where(
            scope.where(login_log),
            not_deleted(login_log),
            like_if_present(login_log.c.user_ip, user_ip),
            like_if_present(login_log.c.username, username),
            between_if_present(login_log.c.create_time, *create_time),
            _status_condition(status),
        )
        async with self._db.session() as session:
            result = await paginate(session, stmt, [login_log.c.id.desc()], page)
        return result.map(LoginLogRespVO.of)

    async def create_login_log(
        self, scope: TenantScope, req: LoginLogCreateReq, session: AsyncSession | None = None
    ) -> None:
        """session 为调用方的事务时随之提交或回滚；为 None 时单独提交（失败日志在业务异常抛出前即落库）。"""
        now = self._db.now()
        values: dict[str, object] = {
            "log_type": req.log_type,
            "trace_id": "",
            "user_type": req.user_type,
            "username": req.username,
            "result": req.result,
            "user_ip": req.user_ip,
            "user_agent": req.user_agent,
            "tenant_id": scope.insert_id(),
            **audit_values(now, req.operator, insert=True),
        }
        if req.user_id is not None:
            values["user_id"] = req.user_id
        if session is not None:
            await insert_returning_id(session, insert(login_log).values(values))
            return
        async with self._db.session() as own, own.begin():
            await insert_returning_id(own, insert(login_log).values(values))


def register(routes: RouteGroup, service: LoginLogService, dicts: DictApi) -> None:
    """管理后台 - 登录日志。"""

    async def login_log_page(request: Request, export: bool) -> PageResult[LoginLogRespVO]:
        """@Valid LoginLogPageReqVO，再取租户（判定权限）；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        user_ip, username = binder.string("userIp"), binder.string("username")
        status = binder.boolean("status")
        create_time = binder.time_range("createTime")
        binder.check()
        scope = await tenant_scope(request)
        page = export_page(page) if export else page
        return await service.get_login_log_page(scope, page, user_ip, username, status, create_time)

    @routes.route(
        "GET",
        "/system/login-log/export-excel",
        require_permission("system:login-log:export"),
        summary="导出登录日志 Excel",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "status": bool | None,
            "createTime": list[str] | None,
            "userIp": str | None,
            "username": str | None,
        },
    )
    async def export_login_log(request: Request) -> Response:
        """LoginLogController#exportLoginLog：登录日志.xls，工作表「数据列表」。"""
        result = await login_log_page(request, True)
        lookup = Dicts(dicts)
        sheet = Sheet("数据列表", "日志主键", "日志类型", "用户账号", "登录结果", "登录 IP", "浏览器 UA", "登录时间")
        for row in result.items:
            sheet.add(
                long(row.id),
                await dict_cell(lookup, DICT_TYPE_LOGIN_TYPE, row.log_type),
                text(row.username),
                await dict_cell(lookup, DICT_TYPE_LOGIN_RESULT, row.result),
                text(row.user_ip),
                text(row.user_agent),
                date_time(row.create_time),
            )
        return await write("登录日志.xls", sheet)

    @routes.route(
        "GET",
        "/system/login-log/get",
        require_permission("system:login-log:query"),
        summary="获得登录日志",
        query={"id": int},
        result=LoginLogRespVO,
    )
    async def get_login_log(request: Request) -> Response:
        log_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_login_log(scope, log_id)
        return success(LoginLogRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/system/login-log/page",
        require_permission("system:login-log:query"),
        summary="获得登录日志分页列表",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "status": bool | None,
            "createTime": list[str] | None,
            "userIp": str | None,
            "username": str | None,
        },
        result=PageResult[LoginLogRespVO],
    )
    async def page_login_log(request: Request) -> Response:
        result = await login_log_page(request, False)
        return success(result.to_wire())
