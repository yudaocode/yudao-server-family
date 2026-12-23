"""管理后台 - SSE，对应 Java module-infra 的 SseController（规则同 Go 参照 `internal/infra/sse`）。"""

from __future__ import annotations

from typing import Annotated

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.enums import USER_TYPE_ADMIN
from app.framework.common.exception import ServiceException
from app.framework.security import AUTHENTICATED, require_permission
from app.framework.sse.handler import PATH, SseConfig
from app.framework.sse.sender import SseSender
from app.framework.web.encoding import dumps
from app.framework.web.request import Int64, ReqModel, bind_json
from app.framework.web.result import RespModel, success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import authorize, login_user, tenant_scope
from app.framework.web.validation import NotEmpty, Size

# 演示消息的类型（SseController.DEMO_MESSAGE_TYPE）
DEMO_MESSAGE_TYPE = "demo-sse-test"
NOT_ENABLED = ServiceException(501, "SSE 未开启，请配置 yudao.sse.enable=true")


class SseConfigRespVO(RespModel):
    """管理后台 - SSE 配置 Response VO。SSE 关闭时没有 SseProperties，路径与间隔为 null。"""

    sse_enabled: bool
    sse_path: str | None
    sse_heartbeat_interval: int | None
    sse_retry_interval: int | None
    websocket_enabled: bool


class SseDemoSendReqVO(ReqModel):
    """管理后台 - SSE 演示消息发送 Request VO。"""

    to_user_id: Annotated[int | None, Int64] = None
    text: Annotated[str | None, NotEmpty("消息内容不能为空"), Size(500, "消息内容不能超过 500 个字符")] = None


def register(routes: RouteGroup, config: SseConfig, sender: SseSender | None, websocket_enabled: bool) -> None:
    """sender 为 None 表示 SSE 关闭（yudao.sse.enable=false，基线默认值）；websocket_enabled 是 yudao.websocket.enable，
    基线默认开启。"""

    @routes.route("GET", "/infra/sse/get-config", AUTHENTICATED, summary="获得 SSE 配置", result=SseConfigRespVO)
    async def get_config(request: Request) -> Response:
        enabled = sender is not None
        return success(
            SseConfigRespVO(
                sse_enabled=enabled,
                sse_path=PATH if enabled else None,
                sse_heartbeat_interval=config.heartbeat_interval_ms if enabled else None,
                sse_retry_interval=config.retry_interval_ms if enabled else None,
                websocket_enabled=websocket_enabled,
            )
        )

    @routes.route(
        "POST",
        "/infra/sse/send-demo",
        require_permission("infra:sse:send"),
        summary="发送 SSE 演示消息",
        body=SseDemoSendReqVO,
        result=str,
    )
    async def send_demo(request: Request) -> Response:
        """SseController#sendDemoMessage：先校验请求体，再判权限码，SSE 关闭时 501；没有 toUserId 时发给当前租户
        全部管理员。返回事件编号。"""
        req = await bind_json(request, SseDemoSendReqVO)
        await authorize(request)
        if sender is None:
            raise NOT_ENABLED
        scope = await tenant_scope(request)
        user = login_user(request)
        assert user is not None
        content = dumps({"fromUserId": user.id, "text": req.text, "single": req.to_user_id is not None})
        event_id = await sender.send(
            scope.tenant_id, "", USER_TYPE_ADMIN, req.to_user_id, DEMO_MESSAGE_TYPE, content.decode("utf-8")
        )
        return success(event_id)
