"""infra 的 WebSocket 演示消息监听（Java module-infra 的 DemoWebSocketMessageListener，规则同 Go 参照
`internal/infra/websocket`）。"""

from __future__ import annotations

import logging

from app.framework.common.enums import USER_TYPE_ADMIN
from app.framework.common.exception import ServiceException
from app.framework.web.body import FieldType, decode_object
from app.framework.websocket.sender import WebSocketSender
from app.framework.websocket.session import Session

logger = logging.getLogger(__name__)

_SEND_FIELDS = {"toUserId": FieldType.LONG, "text": FieldType.STRING}


class DemoListener:
    """处理 demo-message-send，转发为 demo-message-receive。"""

    message_type = "demo-message-send"

    def __init__(self, sender: WebSocketSender) -> None:
        self._sender = sender

    async def on_message(self, session: Session, content: str | None) -> None:
        """content 按 DemoSendMessage（toUserId、text）解析：有 toUserId 时单发给这个管理员，否则群发给全部管理员，
        都限定在发送者会话的租户内（Java 在会话租户下执行监听）。content 为空时 Java 取到 null 后空指针，只记日志。"""
        if not content:
            logger.error("WebSocket 演示消息内容为空", extra={"session": session.id})
            return
        try:
            request = decode_object(content.encode("utf-8"), _SEND_FIELDS)
        except (ServiceException, ValueError) as error:
            logger.error("WebSocket 演示消息解析失败", extra={"session": session.id, "errorType": type(error).__name__})
            return
        to_user_id = request.get("toUserId")
        receive = {"fromUserId": session.user_id, "text": request.get("text"), "single": to_user_id is not None}
        tenant_id = session.tenant_id
        if to_user_id is not None:
            await self._sender.send_object(tenant_id, USER_TYPE_ADMIN, to_user_id, "demo-message-receive", receive)
        else:
            await self._sender.send_object_to_user_type(tenant_id, USER_TYPE_ADMIN, "demo-message-receive", receive)
