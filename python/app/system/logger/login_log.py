"""登录日志写入，对应 Java LoginLogServiceImpl#createLoginLog。

失败、登出日志各自立即提交，后续步骤失败也保留（与 Java 一致）；登录成功日志与更新登录信息、签发令牌在同一事务里
提交，签发失败时不留成功日志（见 auth.service）。trace_id 为空串（没有接入链路追踪，
与 Java 未挂 SkyWalking 时一致）。超长的账号、IP、User-Agent 按列宽截断，避免日志写入失败。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db import Database, audit_values
from app.framework.tenant import TenantScope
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


class LoginLogService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def create_login_log(
        self, scope: TenantScope, req: LoginLogCreateReq, session: AsyncSession | None = None
    ) -> None:
        """session 为调用方的事务时随之提交或回滚；为 None 时单独提交（失败日志在业务异常抛出前即落库）。"""
        now = self._db.now()
        values: dict[str, object] = {
            "log_type": req.log_type,
            "trace_id": "",
            "user_type": req.user_type,
            "username": req.username[:50],
            "result": req.result,
            "user_ip": req.user_ip[:50],
            "user_agent": req.user_agent[:512],
            "tenant_id": scope.insert_id(),
            **audit_values(now, req.operator, insert=True),
        }
        if req.user_id is not None:
            values["user_id"] = req.user_id
        if session is not None:
            await session.execute(insert(login_log).values(values))
            return
        async with self._db.session() as own, own.begin():
            await own.execute(insert(login_log).values(values))
