"""FastAPI 实例、装配与路由挂载，以及单进程单 worker 的启动入口（`python -m app.main`）。

进程内的调度器和推送 Hub（后续阶段）只在单 worker 下成立，所以不开多进程。启动时先连接数据库与 Redis、只读检查
表结构，失败直接退出；再绑定监听地址（端口 0 取随机端口），在日志里输出实际地址。
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import uvicorn
from fastapi import FastAPI
from redis.asyncio import Redis

from app.config import Config, ConfigError, load_config
from app.framework import redis as redis_support
from app.framework.captcha.engine import CaptchaEngine
from app.framework.db import Database, check_columns
from app.framework.logging import STARTUP_LOGGER, setup_logging
from app.framework.web.cors import CorsMiddleware
from app.framework.web.errors import SystemExceptionMiddleware, install_exception_handlers
from app.framework.web.routing import RouteGroup
from app.system.auth import router as auth_router
from app.system.auth.service import AdminAuthService
from app.system.captcha import router as captcha_router
from app.system.logger.login_log import LoginLogService
from app.system.models.tables import required_columns
from app.system.oauth2.client_service import OAuth2ClientService
from app.system.oauth2.token_service import OAuth2TokenService
from app.system.permission.service import PermissionService
from app.system.security_backend import SystemSecurityBackend
from app.system.tenant import router as tenant_router
from app.system.tenant.service import TenantService
from app.system.user.service import AdminUserService

logger = logging.getLogger(__name__)


@dataclass
class Resources:
    database: Database
    redis: Redis

    async def close(self) -> None:
        await self.redis.aclose()
        await self.database.dispose()


def create_app(config: Config, resources: Resources) -> FastAPI:
    """装配依赖与路由。resources 由调用方创建并负责关闭（应用关闭时也会关闭）。"""
    database, redis = resources.database, resources.redis
    tenants = TenantService(database)
    users = AdminUserService(database)
    permissions = PermissionService(database)
    clients = OAuth2ClientService(database)
    tokens = OAuth2TokenService(database, redis, users, clients)
    login_logs = LoginLogService(database)
    captcha = CaptchaEngine(config.captcha_type, config.captcha_water_mark, redis_support.RedisCaptchaStore(redis))
    auth = AdminAuthService(users, tokens, login_logs, permissions, captcha, config.captcha_enable)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await resources.close()

    app = FastAPI(
        title="yudao-server-python",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/doc.html",
        redoc_url=None,
        openapi_url="/v3/api-docs",
    )
    routes = RouteGroup("/admin-api")
    tenant_router.register(routes, tenants)
    auth_router.register(routes, auth)
    captcha_router.register(routes, captcha)
    app.include_router(routes.router)
    app.state.route_group = routes
    app.state.security_backend = SystemSecurityBackend(tokens, tenants, permissions)
    install_exception_handlers(app)
    app.add_middleware(SystemExceptionMiddleware)
    app.add_middleware(CorsMiddleware)
    return app


async def open_resources(config: Config) -> Resources:
    database = Database.connect_mysql(config.database_url, config.time_zone, config.max_open_conns)
    redis = redis_support.connect(config.redis_url)
    try:
        async with database.session() as session:
            await check_columns(session, required_columns())
        await redis.ping()
    except BaseException:
        await redis.aclose()
        await database.dispose()
        raise
    return Resources(database, redis)


async def serve(config: Config) -> None:
    resources = await open_resources(config)
    app = create_app(config, resources)
    family = socket.AF_INET6 if ":" in config.host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((config.host, config.port))
    sock.listen(2048)
    sock.setblocking(False)
    host, port = sock.getsockname()[:2]
    addr = f"[{host}]:{port}" if family == socket.AF_INET6 else f"{host}:{port}"
    uvicorn_config = uvicorn.Config(
        app,
        workers=1,
        loop="asyncio",
        http="h11",
        lifespan="on",
        access_log=False,
        log_config=None,
        server_header=False,
        timeout_graceful_shutdown=30,
    )
    server = uvicorn.Server(uvicorn_config)
    logging.getLogger(STARTUP_LOGGER).info("开始监听", extra={"addr": addr})
    await server.serve(sockets=[sock])


def main() -> None:
    try:
        config = load_config(os.environ)
    except ConfigError as error:
        print(f"配置错误：{error}", file=sys.stderr)
        sys.exit(2)
    setup_logging(config.log_level)
    try:
        asyncio.run(serve(config))
    except KeyboardInterrupt:
        pass
    except Exception as error:
        # 只记错误类型与固定说明，不回显连接串
        logger.error("启动失败", extra={"errorType": type(error).__name__, "error": str(error)})
        sys.exit(1)


if __name__ == "__main__":
    main()
