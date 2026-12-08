"""管理员用户（登录用到的部分），对应 Java AdminUserServiceImpl。"""

from __future__ import annotations

import asyncio

import bcrypt
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db import Database, TooManyResultsError
from app.framework.tenant import TenantScope
from app.system.user import repository

# system_users.login_ip 的列宽
LOGIN_IP_WIDTH = 50


class AdminUserService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def get_user_by_username(self, scope: TenantScope, username: str) -> RowMapping | None:
        """多于一行未删除的同名用户时按系统异常（Java TooManyResultsException）。"""
        async with self._db.session() as session:
            rows = await repository.select_by_username(session, scope, username)
        if len(rows) > 1:
            raise TooManyResultsError("租户下有多个未删除的同名用户")
        return rows[0] if rows else None

    async def get_user_by_mobile(
        self, scope: TenantScope, mobile: str, session: AsyncSession | None = None
    ) -> RowMapping | None:
        """AdminUserServiceImpl#getUserByMobile（AdminUserMapper#selectByMobile 为 selectOne：多于一行未删除的同手机号
        用户时按系统异常）；session 为 None 时从连接池取。"""
        if session is not None:
            rows = await repository.select_by_mobile(session, scope, mobile)
        else:
            async with self._db.session() as own:
                rows = await repository.select_by_mobile(own, scope, mobile)
        if len(rows) > 1:
            raise TooManyResultsError("租户下有多个未删除的同手机号用户")
        return rows[0] if rows else None

    async def get_user(
        self, scope: TenantScope, user_id: int, session: AsyncSession | None = None
    ) -> RowMapping | None:
        """AdminUserServiceImpl#getUser；session 为 None 时从连接池取。"""
        if session is not None:
            return await repository.select_by_id(session, scope, user_id)
        async with self._db.session() as own:
            return await repository.select_by_id(own, scope, user_id)

    async def lock_for_token(self, session: AsyncSession, scope: TenantScope, user_id: int) -> RowMapping | None:
        return await repository.lock_for_token(session, scope, user_id)

    async def update_user_login(
        self, session: AsyncSession, scope: TenantScope, user_id: int, ip: str, operator: int | None
    ) -> None:
        """在调用方的事务里更新最后登录 IP 和时间（同时以排他锁锁住用户行）。login_ip 按列宽截断（Java 遇到超长的
        代理头在 MySQL 严格模式下写库失败，见「与 Java 的差异」）。"""
        await repository.update_login(session, scope, user_id, ip[:LOGIN_IP_WIDTH], self._db.now(), operator)

    @staticmethod
    async def is_password_match(raw: str, encoded: str) -> bool:
        """BCryptPasswordEncoder#matches（放线程池执行）：哈希为空或格式不合法时返回 false。"""
        if not encoded:
            return False
        return await asyncio.to_thread(_bcrypt_matches, raw, encoded)


def _bcrypt_matches(raw: str, encoded: str) -> bool:
    try:
        return bcrypt.checkpw(raw.encode("utf-8"), encoded.encode("utf-8"))
    except ValueError:
        # 哈希格式不合法，或明文超过 72 字节（bcrypt 5 起直接报错）
        return False
