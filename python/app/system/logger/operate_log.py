"""操作日志：写入（framework.operatelog.OperateLogWriter）、分页与详情，对应 Java OperateLogServiceImpl、
OperateLogController。

与 Java 的差异：Java 由 mzt-biz-log 在方法返回后异步写入，这里由最外层 service 在事务提交成功后写入（失败只记
日志）；分页的 userName 按 easy-trans 的做法按租户查用户昵称、不套数据权限。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import RowMapping, insert, select
from starlette.requests import Request
from starlette.responses import Response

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
from app.framework.excel import Sheet, export_page, integer, long, text, write
from app.framework.operatelog import OperateRecord, OperateRequest
from app.framework.security import require_permission
from app.framework.tenant import TenantScope
from app.framework.web.params import QueryBinder, TimeRange, required_long
from app.framework.web.request import Params
from app.framework.web.result import RespModel, success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import tenant_scope
from app.system.models.tables import operate_log, users


class OperateLogRespVO(RespModel):
    id: int
    trace_id: str | None
    user_id: int
    user_name: str | None
    user_type: int
    type: str | None
    sub_type: str | None
    biz_id: int
    action: str | None
    extra: str | None
    request_method: str | None
    request_url: str | None
    user_ip: str | None
    user_agent: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping, user_name: str | None = None) -> OperateLogRespVO:
        return cls(
            id=row["id"],
            trace_id=row["trace_id"],
            user_id=row["user_id"],
            user_name=user_name,
            user_type=row["user_type"],
            type=row["type"],
            sub_type=row["sub_type"],
            biz_id=row["biz_id"],
            action=row["action"],
            extra=row["extra"],
            request_method=row["request_method"],
            request_url=row["request_url"],
            user_ip=row["user_ip"],
            user_agent=row["user_agent"],
            create_time=row["create_time"],
        )


class OperateLogService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def create_operate_logs(
        self, tenant_id: int, request: OperateRequest, records: Sequence[OperateRecord]
    ) -> None:
        """OperateLogServiceImpl#createOperateLog。trace_id 取列默认值空串（未接入链路追踪）；creator、
        updater 写操作人（Java 的线程池经 TtlRunnable 装饰，异步线程里仍有登录用户）。超长文本不截断，由数据库拒绝。"""
        if request.user_id is None:
            return
        now = self._db.now()
        rows = [
            {
                "user_id": request.user_id,
                "user_type": request.user_type,
                "type": record.type,
                "sub_type": record.sub_type,
                "biz_id": record.biz_id,
                "action": record.action,
                "extra": record.extra,
                "request_method": request.method,
                "request_url": request.url,
                "user_ip": request.user_ip,
                "user_agent": request.user_agent,
                "tenant_id": tenant_id,
                **audit_values(now, request.user_id, insert=True),
            }
            for record in records
        ]
        async with self._db.session() as session, session.begin():
            for row in rows:
                await insert_returning_id(session, insert(operate_log).values(row))

    async def get_operate_log(self, scope: TenantScope, log_id: int) -> RowMapping | None:
        stmt = select(operate_log).where(scope.where(operate_log), not_deleted(operate_log), operate_log.c.id == log_id)
        async with self._db.session() as session:
            return await first_mapping(session, stmt.limit(1))

    async def get_operate_log_page(
        self,
        scope: TenantScope,
        page: PageParam,
        user_id: int | None,
        biz_id: int | None,
        log_type: str | None,
        sub_type: str | None,
        action: str | None,
        create_time: TimeRange,
    ) -> PageResult[OperateLogRespVO]:
        """OperateLogMapper#selectPage，按 id 倒序；按 @TransMethodResult 填 userName。"""
        stmt = select(operate_log).where(
            scope.where(operate_log),
            not_deleted(operate_log),
            eq_if_present(operate_log.c.user_id, user_id),
            eq_if_present(operate_log.c.biz_id, biz_id),
            like_if_present(operate_log.c.type, log_type),
            like_if_present(operate_log.c.sub_type, sub_type),
            like_if_present(operate_log.c.action, action),
            between_if_present(operate_log.c.create_time, *create_time),
        )
        async with self._db.session() as session:
            result = await paginate(session, stmt, [operate_log.c.id.desc()], page)
            names: dict[int, str] = {}
            ids = list(dict.fromkeys(row["user_id"] for row in result.items))
            if ids:
                name_stmt = select(users.c.id, users.c.nickname).where(
                    scope.where(users), not_deleted(users), users.c.id.in_(ids)
                )
                names = {row.id: row.nickname for row in await session.execute(name_stmt)}
        return result.map(lambda row: OperateLogRespVO.of(row, names.get(row["user_id"])))


def register(routes: RouteGroup, service: OperateLogService) -> None:
    """管理后台 - 操作日志。"""

    async def operate_log_page(request: Request, export: bool) -> PageResult[OperateLogRespVO]:
        """@Valid OperateLogPageReqVO，再取租户（判定权限）；导出时不分页。"""
        binder = await QueryBinder.of(request)
        page = binder.page()
        user_id, biz_id = binder.int64("userId"), binder.int64("bizId")
        log_type, sub_type, action = binder.string("type"), binder.string("subType"), binder.string("action")
        create_time = binder.time_range("createTime")
        binder.check()
        scope = await tenant_scope(request)
        page = export_page(page) if export else page
        return await service.get_operate_log_page(scope, page, user_id, biz_id, log_type, sub_type, action, create_time)

    @routes.route(
        "GET",
        "/system/operate-log/export-excel",
        require_permission("system:operate-log:export"),
        summary="导出操作日志",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "userId": int | None,
            "bizId": int | None,
            "type": str | None,
            "subType": str | None,
            "action": str | None,
        },
    )
    async def export_operate_log(request: Request) -> Response:
        """OperateLogController#exportOperateLog：操作日志.xls，工作表「数据列表」；@TransMethodResult 填
        操作人昵称。「用户类型」只有 @DictFormat 没有 DictConvert 转换器，照写整数。"""
        result = await operate_log_page(request, True)
        sheet = Sheet("数据列表", "日志编号", "操作人", "用户类型", "操作模块类型", "操作名", "操作模块业务编号")
        for row in result.items:
            sheet.add(
                long(row.id),
                text(row.user_name),
                integer(row.user_type),
                text(row.type),
                text(row.sub_type),
                long(row.biz_id),
            )
        return await write("操作日志.xls", sheet)

    @routes.route(
        "GET",
        "/system/operate-log/get",
        require_permission("system:operate-log:query"),
        summary="查看操作日志",
        query={"id": int},
        result=OperateLogRespVO,
    )
    async def get_operate_log(request: Request) -> Response:
        """OperateLogController#getOperateLog：没有 @TransMethodResult，userName 为 null。"""
        log_id = required_long(await Params.of(request), "id")
        scope = await tenant_scope(request)
        row = await service.get_operate_log(scope, log_id)
        return success(OperateLogRespVO.of(row) if row is not None else None)

    @routes.route(
        "GET",
        "/system/operate-log/page",
        require_permission("system:operate-log:query"),
        summary="查看操作日志分页列表",
        query={
            "pageNo": int | None,
            "pageSize": int | None,
            "createTime": list[str] | None,
            "userId": int | None,
            "bizId": int | None,
            "type": str | None,
            "subType": str | None,
            "action": str | None,
        },
        result=PageResult[OperateLogRespVO],
    )
    async def page_operate_log(request: Request) -> Response:
        return success((await operate_log_page(request, False)).to_wire())
