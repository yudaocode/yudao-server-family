"""SSE 连接（SseConnection）与连接登记（SseEmitterSessionManager）。"""

from __future__ import annotations

import asyncio
import enum
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime

from app.framework.sse.close_reason import REASON_REPLACED, REASON_SHUTDOWN, CloseReason
from app.framework.sse.encoder import encode_close, random_hex

logger = logging.getLogger(__name__)

# 连接编号前缀（SseConnection.CONNECTION_ID_PREFIX）
CONNECTION_ID_PREFIX = "sse:"

Writer = Callable[[bytes], Awaitable[None]]


class SendResult(enum.Enum):
    SUCCESS = enum.auto()
    # 等发送锁超时，本条跳过，计入连续失败次数
    SKIPPED = enum.auto()
    # 连接已关闭或写出失败，连接不可再用
    FAILED = enum.auto()


class ConnectionCompletedError(RuntimeError):
    """SseEmitter#complete 之后不能再发送。"""


def now_millis() -> int:
    return time.time_ns() // 1_000_000


def user_key(tenant_id: int, user_type: int, user_id: int) -> str:
    """SseConnection#buildUserKey：租户:用户类型:用户编号。"""
    return f"{tenant_id}:{user_type}:{user_id}"


class Connection:
    """一条 SSE 连接。同一连接的写出由发送锁串行化，等锁超过发送超时时间即跳过；每次写出同样以发送超时时间为上限。"""

    def __init__(
        self,
        *,
        tenant_id: int,
        user_type: int,
        user_id: int,
        client_id: str,
        expires_time: datetime | None,
        writer: Writer,
        write_timeout: float,
        token: str = "",
    ) -> None:
        self.id = CONNECTION_ID_PREFIX + random_hex()
        self.tenant_id, self.user_type, self.user_id = tenant_id, user_type, user_id
        self.client_id = client_id
        # 建连时的令牌，供凭据复核（push_recheck）；单测构造时为空，不复核
        self.token = token
        self.expires_time = expires_time
        self.last_active = now_millis()
        self.failures = 0
        self.closed = False
        self.completed = False
        self.lock = asyncio.Lock()
        self.done = asyncio.Event()
        self._writer = writer
        self._write_timeout = write_timeout

    @property
    def user_key(self) -> str:
        return user_key(self.tenant_id, self.user_type, self.user_id)

    async def try_lock(self, wait_seconds: float) -> bool:
        """ReentrantLock#tryLock(timeout)。"""
        try:
            await asyncio.wait_for(self.lock.acquire(), wait_seconds)
        except TimeoutError:
            return False
        return True

    async def send(self, frame: bytes, wait_seconds: float) -> SendResult:
        """SseConnection#send：已关闭返回失败；等锁超时记一次失败并跳过；写出成功时刷新活跃时间、清零失败次数。"""
        if self.closed:
            return SendResult.FAILED
        if not await self.try_lock(wait_seconds):
            self.failures += 1
            return SendResult.SKIPPED
        try:
            if self.closed:
                return SendResult.FAILED
            try:
                await self.write(frame)
            except (OSError, RuntimeError, TimeoutError):
                return SendResult.FAILED
        finally:
            self.lock.release()
        self.last_active = now_millis()
        self.failures = 0
        return SendResult.SUCCESS

    async def close_with_last_event(self, frame: bytes, wait_seconds: float) -> None:
        """SseConnection#closeWithLastEvent：拿到锁时先发最后一个事件（失败忽略），之后都结束响应。"""
        locked = await self.try_lock(wait_seconds)
        try:
            if locked:
                try:
                    await self.write(frame)
                except (OSError, RuntimeError, TimeoutError):
                    pass
            self.complete()
        finally:
            if locked:
                self.lock.release()

    async def write(self, frame: bytes) -> None:
        """调用方持有发送锁。写出以发送超时时间为上限。"""
        if self.completed:
            raise ConnectionCompletedError("SSE 连接已结束")
        await asyncio.wait_for(self._writer(frame), self._write_timeout)

    def complete(self) -> None:
        """SseEmitter#complete：通知处理请求的协程结束响应。"""
        if not self.completed:
            self.completed = True
            self.done.set()

    def mark_closed(self) -> bool:
        """首次标记关闭时返回 True。"""
        if self.closed:
            return False
        self.closed = True
        return True


class Manager:
    """按连接编号与用户键索引，同一用户同一 clientId 的新连接顶替旧连接。"""

    def __init__(self, send_timeout: float) -> None:
        self.send_timeout = send_timeout
        self._connections: dict[str, Connection] = {}
        # 用户键到连接（按登记顺序，CopyOnWriteArraySet）
        self._users: dict[str, list[Connection]] = {}
        self.is_shutdown = False

    async def register(self, connection: Connection) -> bool:
        """停机中或连接已关闭时返回 False；被顶替的旧连接先移出索引，再发 close REPLACED。"""
        if self.is_shutdown or connection.closed:
            return False
        replaced = None
        if connection.client_id:
            replaced = next(
                (c for c in self._users.get(connection.user_key, []) if c.client_id == connection.client_id), None
            )
        if replaced is not None:
            self._remove_index(replaced)
        self._connections[connection.id] = connection
        self._users.setdefault(connection.user_key, []).append(connection)
        if replaced is not None:
            await self.close(replaced, REASON_REPLACED)
        if self.is_shutdown:
            self.remove(connection)
            return False
        return True

    def remove(self, connection: Connection) -> None:
        self._remove_index(connection)

    def _remove_index(self, connection: Connection) -> None:
        """只移除同一个连接对象（ConcurrentMap#remove(key, value)）。"""
        if self._connections.get(connection.id) is connection:
            del self._connections[connection.id]
        key = connection.user_key
        kept = [c for c in self._users.get(key, []) if c is not connection]
        if kept:
            self._users[key] = kept
        else:
            self._users.pop(key, None)

    async def close(self, connection: Connection, reason: CloseReason) -> None:
        """首次关闭时发送 close 事件并结束响应；已关闭的只移出索引。"""
        if not connection.mark_closed():
            self.remove(connection)
            return
        await connection.close_with_last_event(encode_close(reason), self.send_timeout)
        self.remove(connection)
        logger.info(
            "SSE 连接已关闭", extra={"connection": connection.id, "user": connection.user_key, "reason": reason.name}
        )

    def abort(self, connection: Connection) -> None:
        """不发 close 事件，直接结束响应并移出索引（发送失败、连接超时、僵尸连接）。"""
        if connection.mark_closed():
            connection.complete()
        self.remove(connection)

    async def shutdown(self) -> None:
        """拒绝新连接，向全部连接发 close SHUTDOWN。"""
        self.is_shutdown = True
        connections = self.all()
        await asyncio.gather(*(self.close(c, REASON_SHUTDOWN) for c in connections))
        if connections:
            logger.info("已关闭 SSE 连接", extra={"count": len(connections)})

    def get(self, connection_id: str) -> Connection | None:
        return self._connections.get(connection_id)

    def all(self) -> list[Connection]:
        return list(self._connections.values())

    def user_connections(self, tenant_id: int | None, user_type: int, user_id: int) -> list[Connection]:
        """getConnectionList(tenantId, userType, userId)：有租户时按用户键取，否则在全部连接里按类型与用户过滤。"""
        if tenant_id is not None:
            return list(self._users.get(user_key(tenant_id, user_type, user_id), []))
        return self._filter(None, user_type, user_id)

    def type_connections(self, tenant_id: int | None, user_type: int) -> list[Connection]:
        """getConnectionList(tenantId, userType)：租户为 None 时不按租户过滤。"""
        return self._filter(tenant_id, user_type, None)

    def _filter(self, tenant_id: int | None, user_type: int, user_id: int | None) -> list[Connection]:
        return [
            c
            for c in self.all()
            if (tenant_id is None or c.tenant_id == tenant_id)
            and c.user_type == user_type
            and (user_id is None or c.user_id == user_id)
        ]
