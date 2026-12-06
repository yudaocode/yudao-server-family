"""登录日志写入，对应 Java LoginLogServiceImpl#createLoginLog。

登录流程不在事务里：每条日志立即落库，后续步骤失败也保留（与 Java 一致）。trace_id 为空串（没有接入链路追踪，
与 Java 未挂 SkyWalking 时一致）。超长的账号、IP、User-Agent 按列宽截断，避免日志写入失败。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import insert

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

    async def create_login_log(self, scope: TenantScope, req: LoginLogCreateReq) -> None:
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
        async with self._db.session() as session, session.begin():
            await session.execute(insert(login_log).values(values))
