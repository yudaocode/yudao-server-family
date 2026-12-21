"""已建立的 WebSocket 连接（Java WebSocketSession 与属性里的登录用户、clientId）与本进程的会话登记
（WebSocketSessionManagerImpl）。"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from starlette.websockets import WebSocket

from app.framework.security import LoginUser

logger = logging.getLogger(__name__)

# 单次发送的时间上限（ConcurrentWebSocketSessionDecorator 的 sendTimeLimit 5 秒）
SEND_TIME_LIMIT = 5.0
# 发出关闭帧后等待对端回关闭帧的时间，超时直接结束
CLOSE_WAIT = 5.0
# 同一用户、同一 clientId、同一租户的新连接替换旧连接时，旧连接的关闭码（CLOSE_STATUS_REPLACED）
CLOSE_REPLACED = 4001
CLOSE_GOING_AWAY = 1001


class Session:
    """一个已建立的 WebSocket 连接。写入串行（同一会话的发送不并发），关闭只发一次关闭帧。"""

    def __init__(self, session_id: str, websocket: WebSocket, user: LoginUser, client_id: str, token: str = "") -> None:
        self.id = session_id
        self.websocket = websocket
        self.user = user
        self.client_id = client_id
        # 建连时的令牌，供凭据复核（push_recheck）；单测构造时为空，不复核
        self.token = token
        # 已发出关闭帧（Java 的会话已关闭，isOpen 为 false）：之后收到的消息不再处理，发送跳过
        self.closing = False
        self._write_lock = asyncio.Lock()

    @property
    def user_id(self) -> int:
        """WebSocketFrameworkUtils#getLoginUserId。"""
        return self.user.id

    @property
    def user_type(self) -> int:
        return self.user.user_type

    @property
    def tenant_id(self) -> int:
        """WebSocketFrameworkUtils#getTenantId。"""
        return self.user.tenant_id

    async def send_text(self, text: str) -> None:
        """发送文本帧；超过发送时限或失败时连接已不可靠，标记关闭后抛出。"""
        async with self._write_lock:
            try:
                await asyncio.wait_for(self.websocket.send_text(text), SEND_TIME_LIMIT)
            except Exception:
                self.closing = True
                raise

    async def close(self, code: int, reason: str = "") -> None:
        """发出关闭帧（WebSocketSession#close(CloseStatus)），对端回关闭帧后由读循环结束；只发一次。"""
        if self.closing:
            return
        self.closing = True
        async with self._write_lock:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.websocket.close(code, reason), SEND_TIME_LIMIT)


class SessionManager:
    """按会话编号，以及按用户类型、用户编号索引；一个用户可以有多个会话。"""

    def __init__(self) -> None:
        self._by_id: dict[str, Session] = {}
        self._by_user: dict[int, dict[int, list[Session]]] = {}

    def add(self, session: Session) -> None:
        self._by_id[session.id] = session
        users = self._by_user.setdefault(session.user_type, {})
        users.setdefault(session.user_id, []).append(session)

    def remove(self, session: Session) -> None:
        """移除会话，重复移除不报错；用户没有会话时删掉这个用户。"""
        self._by_id.pop(session.id, None)
        users = self._by_user.get(session.user_type)
        if users is None:
            return
        kept = [item for item in users.get(session.user_id, []) if item.id != session.id]
        if kept:
            users[session.user_id] = kept
        else:
            users.pop(session.user_id, None)

    def get(self, session_id: str) -> Session | None:
        return self._by_id.get(session_id)

    def user_sessions(self, user_type: int, user_id: int) -> list[Session]:
        """getSessionList(userType, userId)，不按租户过滤。"""
        return list(self._by_user.get(user_type, {}).get(user_id, []))

    def type_sessions(self, user_type: int) -> list[Session]:
        """getSessionList(userType)；租户由调用方过滤。"""
        return [session for sessions in self._by_user.get(user_type, {}).values() for session in sessions]

    def all(self) -> list[Session]:
        return list(self._by_id.values())
