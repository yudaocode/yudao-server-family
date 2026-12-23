"""管理后台 - Redis 监控，对应 Java RedisController。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.security import require_permission
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize
from app.infra.redis.monitor import RedisMonitorRespVO, RedisMonitorService


def register(routes: RouteGroup, service: RedisMonitorService) -> None:
    @routes.route(
        "GET",
        "/infra/redis/get-monitor-info",
        require_permission("infra:redis:get-monitor-info"),
        summary="获得 Redis 监控信息",
        result=RedisMonitorRespVO,
    )
    async def get_redis_monitor_info(request: Request) -> Response:
        await authorize(request)
        return success(await service.get_monitor_info())
