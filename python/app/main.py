"""FastAPI 实例与中间件，以及单进程单 worker 的启动入口（`python -m app.main`）。

装配在 `assembly`，路由注册在 `routes`，资源与停机顺序在 `lifecycle`。每进程单 worker，跨实例调度与广播推送分别配置。
启动时先连接数据库与 Redis、只读检查表结构，失败直接退出；再绑定监听地址（端口 0
取随机端口），在日志里输出实际地址。
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app.assembly import build_services
from app.config import Config, ConfigError, load_config
from app.framework.config import STARTUP_LOGGER, setup_logging
from app.framework.db import SchemaCheckError
from app.framework.security.push_recheck import PushCredentialRecheck
from app.framework.web.apilog import ApiLogConfig
from app.framework.web.apilog_middleware import ApiLogMiddleware
from app.framework.web.cors import CorsMiddleware
from app.framework.web.errors import SystemExceptionMiddleware, install_exception_handlers
from app.framework.web.firewall import ConnectorMiddleware, HttpFirewallMiddleware
from app.framework.web.multipart import MultipartMiddleware
from app.framework.web.openapi import YudaoFastAPI
from app.framework.websocket.handler import MAX_FRAME_BYTES, HandshakeH11Protocol, TomcatWSProtocol
from app.lifecycle import Resources, Server, close_long_connections, open_resources, shutdown, start_services
from app.routes import register_routes
from app.system.security import SystemSecurityBackend

logger = logging.getLogger(__name__)


def create_app(config: Config, resources: Resources) -> FastAPI:
    """装配依赖与路由。resources 由调用方创建并负责关闭（应用关闭时也会关闭）。"""
    services = build_services(config, resources)
    security_backend = SystemSecurityBackend(services.tokens, services.tenants, services.permissions)
    push_recheck = PushCredentialRecheck(
        security_backend,
        services.ws_handler.manager,
        services.sse_handler.manager if services.sse_handler is not None else None,
        config.push_recheck,
    )

    async def close_connections() -> None:
        await push_recheck.shutdown()
        await close_long_connections(services)

    async def shutdown_app() -> None:
        await push_recheck.shutdown()
        await shutdown(services, resources)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if services.sse_handler is not None:
            services.sse_handler.start()
        push_recheck.start()
        try:
            async with AsyncExitStack() as stack:
                for sender in (services.ws_sender, services.sse_sender):
                    if sender and sender.bus:
                        await sender.bus.start(stack, resources.redis, sender.receive)
                await start_services(services)
                yield
        finally:
            await shutdown_app()

    app = YudaoFastAPI(
        title="yudao-server-python",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/doc.html" if config.openapi_enable else None,
        redoc_url=None,
        openapi_url="/v3/api-docs" if config.openapi_enable else None,
        # Spring 6 不匹配尾斜杠：/path/ 按不存在的路径处理，不做 307 重定向
        redirect_slashes=False,
    )
    app.state.route_group = register_routes(app, services, config)
    app.state.security_backend = security_backend
    # 查询参数里不带时区的日期时间按服务端时区解析（与数据库连接、Java 服务端时区一致）
    app.state.time_zone = config.time_zone
    app.state.api_log_dispatcher = services.api_log_dispatcher
    app.state.post_commit = services.post_commit
    install_exception_handlers(app)
    # 由内到外：系统异常兜底 → 请求防火墙 → API 日志（缓存请求体、访问日志）→ multipart 解析 → CORS → 连接器的地址检查
    app.add_middleware(SystemExceptionMiddleware)
    app.add_middleware(HttpFirewallMiddleware)
    app.add_middleware(ApiLogMiddleware, config=ApiLogConfig(services.api_log_dispatcher, config.access_log_enable))
    app.add_middleware(MultipartMiddleware)
    app.add_middleware(CorsMiddleware)
    app.add_middleware(ConnectorMiddleware)
    app.state.shutdown = shutdown_app
    app.state.close_long_connections = close_connections
    app.state.sse_handler = services.sse_handler
    app.state.ws_handler = services.ws_handler
    return app


def _listen(host: str, port: int) -> socket.socket:
    """绑定并监听；失败时关闭套接字再抛出。"""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.listen(2048)
        sock.setblocking(False)
    except BaseException:
        sock.close()
        raise
    return sock


async def serve(config: Config) -> None:
    resources = await open_resources(config)
    try:
        app = create_app(config, resources)
        sock = _listen(config.host, config.port)
    except BaseException:
        await resources.close()
        raise
    family = sock.family
    host, port = sock.getsockname()[:2]
    addr = f"[{host}]:{port}" if family == socket.AF_INET6 else f"{host}:{port}"
    uvicorn_config = uvicorn.Config(
        app,
        workers=1,
        loop="asyncio",
        # 只把通过 Spring 握手校验的升级请求交给 wsproto，其余由 /infra/ws 的 HTTP 路由按 Spring 的状态码回应
        http=HandshakeH11Protocol,
        # wsproto 实现，解析失败时按 Tomcat 回关闭帧（如非法 UTF-8 的 1007）
        ws=TomcatWSProtocol,
        ws_max_size=MAX_FRAME_BYTES,
        ws_per_message_deflate=True,
        lifespan="on",
        access_log=False,
        log_config=None,
        server_header=False,
        timeout_graceful_shutdown=30,
    )
    server = Server(uvicorn_config, app.state.close_long_connections)
    logging.getLogger(STARTUP_LOGGER).info("开始监听", extra={"addr": addr})
    try:
        await server.serve(sockets=[sock])
        if not server.started:
            raise RuntimeError("应用启动失败")
    finally:
        sock.close()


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
        # 只有表结构检查的信息（表名、列名）可以回显；其它异常（驱动、网络）的信息可能带连接串，只记类型
        extra: dict[str, str] = {"errorType": type(error).__name__}
        if isinstance(error, SchemaCheckError):
            extra["error"] = str(error)
        logger.error("启动失败", extra=extra)
        sys.exit(1)


if __name__ == "__main__":
    main()
