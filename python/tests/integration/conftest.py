"""真库集成测试的夹具：只读取显式提供的专用库连接（YUDAO_TEST_DATABASE_URL、YUDAO_TEST_REDIS_URL），缺少时报错退出，
不回退到其它库。库须是用仓库根 sql/mysql/ruoyi-vue-pro.sql 新建的专用库（e2e/python/run.sh --suite integration 会建）。
测试数据在用例里现场创建，名字带随机后缀，互不影响。"""

from __future__ import annotations

import os
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

import bcrypt
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.config import load_config
from app.framework.db import Database
from app.main import Resources, create_app, open_resources

SHANGHAI = ZoneInfo("Asia/Shanghai")


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.exit(f"真库集成测试需要 {name}（本轮专用库的连接），不回退到其它库", returncode=2)
    return value


@dataclass
class Env:
    resources: Resources
    client: httpx.AsyncClient
    captcha_enable: bool
    app: FastAPI

    @property
    def db(self) -> Database:
        return self.resources.database

    async def sql(self, statement: str, **params: Any) -> list[Any]:
        async with self.db.session() as session, session.begin():
            result = await session.execute(text(statement), params)
            return list(result.fetchall()) if result.returns_rows else []

    async def insert(self, statement: str, **params: Any) -> int:
        async with self.db.session() as session, session.begin():
            await session.execute(text(statement), params)
            return int((await session.execute(text("SELECT LAST_INSERT_ID()"))).scalar_one())

    async def create_tenant(
        self, name: str | None = None, status: int = 0, expire: str = "2099-01-01 00:00:00", website: str = ""
    ) -> int:
        return await self.insert(
            "INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count)"
            " VALUES (:name, 'it', :status, :website, 0, :expire, 100)",
            name=name or "it-" + secrets.token_hex(4),
            status=status,
            website=website,
            expire=expire,
        )

    async def create_user(self, tenant_id: int, username: str, password: str, status: int = 0) -> int:
        hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode().replace("$2b$", "$2a$", 1)
        return await self.insert(
            "INSERT INTO system_users (username, password, nickname, status, tenant_id) "
            "VALUES (:username, :password, :username, :status, :tenant)",
            username=username,
            password=hashed,
            status=status,
            tenant=tenant_id,
        )

    async def create_role(self, tenant_id: int, code: str, status: int = 0, name: str = "it 角色") -> int:
        """系统内置角色（type=1）。同一租户里多次调用时，需要按名称查重的用例传入各自的 name。"""
        return await self.insert(
            "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) "
            "VALUES (:name, :code, 0, 1, '', :status, 1, :tenant)",
            name=name,
            code=code,
            status=status,
            tenant=tenant_id,
        )

    async def grant_role(self, user_id: int, role_id: int, tenant_id: int) -> None:
        await self.insert(
            "INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES (:u, :r, :t)",
            u=user_id,
            r=role_id,
            t=tenant_id,
        )

    async def create_admin(self, tenant_id: int) -> tuple[int, str, str]:
        username, password = "it" + secrets.token_hex(5), "Pw" + secrets.token_hex(5)
        user_id = await self.create_user(tenant_id, username, password)
        role_id = await self.create_role(tenant_id, "super_admin", name="it 超级管理员")
        await self.grant_role(user_id, role_id, tenant_id)
        return user_id, username, password


@pytest.fixture
async def env() -> AsyncIterator[Env]:
    config = load_config(
        {
            "YUDAO_DATABASE_URL": _require("YUDAO_TEST_DATABASE_URL"),
            "YUDAO_REDIS_URL": _require("YUDAO_TEST_REDIS_URL"),
            "YUDAO_CAPTCHA_ENABLE": os.environ.get("YUDAO_TEST_CAPTCHA_ENABLE", "true"),
            "YUDAO_DATABASE_MAX_OPEN_CONNS": os.environ.get("YUDAO_TEST_DATABASE_MAX_OPEN_CONNS", "5"),
        }
    )
    resources = await open_resources(config)
    app = create_app(config, resources)
    transport = httpx.ASGITransport(app=app, client=("10.1.2.3", 50000))
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield Env(resources, client, config.captcha_enable, app)
    finally:
        # 与应用停机一致：先等提交后的缓存任务，再关闭连接
        await app.state.shutdown()
