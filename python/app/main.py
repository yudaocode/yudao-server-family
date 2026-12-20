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
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

import uvicorn
from fastapi import FastAPI
from redis.asyncio import Redis

from app.config import Config, ConfigError, load_config
from app.framework import redis as redis_support
from app.framework.apilog.dispatcher import ApiLogDispatcher
from app.framework.captcha.engine import CaptchaEngine
from app.framework.config import STARTUP_LOGGER, setup_logging
from app.framework.db import Database, SchemaCheckError, check_columns
from app.framework.operatelog import PostCommitLogWriter
from app.framework.sse.handler import SseHandler
from app.framework.sse.manager import Manager as SseManager
from app.framework.sse.sender import SseSender
from app.framework.web.apilog import ApiLogConfig
from app.framework.web.apilog_middleware import ApiLogMiddleware
from app.framework.web.cors import CorsMiddleware
from app.framework.web.errors import SystemExceptionMiddleware, install_exception_handlers
from app.framework.web.multipart import MultipartMiddleware
from app.framework.web.routing import RouteGroup
from app.framework.websocket.handler import MAX_FRAME_BYTES, HandshakeH11Protocol, WebSocketHandler
from app.framework.websocket.sender import WebSocketSender
from app.framework.websocket.session import SessionManager
from app.infra.codegen import router as codegen_router
from app.infra.codegen.service import CodegenService
from app.infra.config import router as config_router
from app.infra.config.service import ConfigService
from app.infra.datasource import router as data_source_config_router
from app.infra.datasource.service import DataSourceConfigService
from app.infra.file import router as file_router
from app.infra.file.config_service import FileConfigService
from app.infra.file.service import FileService
from app.infra.job import log as job_log_router
from app.infra.job.log import JobLogService
from app.infra.logger import router as api_log_router
from app.infra.logger.service import ApiLogService
from app.infra.models.tables import required_columns as infra_required_columns
from app.infra.redis import router as redis_router
from app.infra.redis.monitor import RedisMonitorService
from app.infra.sse import router as sse_router
from app.infra.websocket.demo import DemoListener
from app.system.auth import router as auth_router
from app.system.auth.qrcode import AuthQrcodeService
from app.system.auth.service import AdminAuthService
from app.system.captcha import router as captcha_router
from app.system.dept import router as dept_router
from app.system.dept.service import DeptService
from app.system.dict import router as dict_router
from app.system.dict.service import DictService
from app.system.ip import router as area_router
from app.system.logger import login_log, operate_log
from app.system.logger.login_log import LoginLogService
from app.system.logger.operate_log import OperateLogService
from app.system.mail import router as mail_router
from app.system.mail.service import MailService
from app.system.models.tables import required_columns
from app.system.notice import router as notice_router
from app.system.notice.service import NoticeService
from app.system.notify import router as notify_router
from app.system.notify.service import NotifyService
from app.system.oauth2 import client_router as oauth2_client_router
from app.system.oauth2 import token_router as oauth2_token_router
from app.system.oauth2.client_service import OAuth2ClientService
from app.system.oauth2.token_service import OAuth2TokenService
from app.system.permission import router as permission_router
from app.system.permission.grant import PermissionGrantService
from app.system.permission.menu import MenuService
from app.system.permission.role import RoleService
from app.system.permission.service import PermissionService
from app.system.post import router as post_router
from app.system.post.service import PostService
from app.system.security import SystemSecurityBackend
from app.system.sms import router as sms_router
from app.system.sms.code import SmsCodeConfig, SmsCodeService
from app.system.sms.service import SmsService
from app.system.social import router as social_router
from app.system.social.provider import RedisStateStore, SocialPlatform
from app.system.social.service import SocialService
from app.system.tenant import router as tenant_router
from app.system.tenant.admin import TenantAdminService
from app.system.tenant.service import TenantService
from app.system.user import router as user_router
from app.system.user.admin import UserAdminService
from app.system.user.service import AdminUserService

logger = logging.getLogger(__name__)

# 停机时等待提交后副作用（Redis 缓存写入、删除，操作日志写入）的上限，超时的任务取消
POST_COMMIT_DRAIN_SECONDS = 10.0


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
    depts = DeptService(database)
    posts = PostService(database)
    dicts = DictService(database)
    configs = ConfigService(database)
    data_source_configs = DataSourceConfigService(database, config.encryptor, config.database_url)
    codegen = CodegenService(database, data_source_configs)
    file_configs = FileConfigService(database)
    files = FileService(database, file_configs)
    permissions = PermissionService(database, depts)
    grants = PermissionGrantService(database, permissions)
    operate_logs = OperateLogService(database)
    clients = OAuth2ClientService(database)
    tokens = OAuth2TokenService(database, redis, users, clients)
    # 提交后的副作用共用一个 PostCommitTasks：令牌缓存写入、删除与操作日志写入不随请求取消，停机时一起排空
    post_commit = tokens.post_commit
    log_writer = PostCommitLogWriter(operate_logs, post_commit)
    roles = RoleService(database, log_writer)
    menus = MenuService(database, permissions)
    login_logs = LoginLogService(database)
    captcha = CaptchaEngine(config.captcha_type, config.captcha_water_mark, redis_support.RedisCaptchaStore(redis))
    auth = AdminAuthService(users, tokens, login_logs, permissions, captcha, config.captcha_enable, database)
    # 社交平台请求的 state 存 Redis；测试时可改发到本机的假平台（YUDAO_SOCIAL_API_BASE_OVERRIDE）
    if config.social_api_base_override:
        logger.warning(
            "社交平台请求改发到测试地址（YUDAO_SOCIAL_API_BASE_OVERRIDE，仅供测试）",
            extra={"addr": config.social_api_base_override},
        )
    socials = SocialService(database, redis, SocialPlatform(RedisStateStore(redis), config.social_api_base_override))
    auth.set_social(socials)
    user_admin = UserAdminService(database, users, depts, posts, permissions, dicts, tokens, log_writer)
    sms = SmsService(database)
    sms_codes = SmsCodeService(
        database, redis, sms, SmsCodeConfig(begin_code=config.sms_code_begin, end_code=config.sms_code_end), post_commit
    )
    auth.set_sms(sms_codes, user_admin)
    auth.set_qrcode(AuthQrcodeService(redis))

    async def config_value(key: str) -> str | None:
        """ConfigApi#getConfigValueByKey：参数不存在时为 None。"""
        found = await configs.get_config_by_key(key)
        return None if found is None else found["value"]

    user_admin.set_config_value(config_value)
    tenant_admin = TenantAdminService(database, user_admin, roles, permissions, grants, log_writer)
    api_logs = ApiLogService(database)
    job_logs = JobLogService(database)
    api_log_dispatcher = ApiLogDispatcher(api_logs)
    notices = NoticeService(database)
    notifies = NotifyService(database)
    mails = MailService(database)
    redis_monitor = RedisMonitorService(redis)
    # yudao.sse.enable=false（默认）时没有连接路由，发送入口什么也不做
    sse_sender: SseSender | None = None
    sse_handler: SseHandler | None = None
    if config.sse.enable:
        sse_manager = SseManager(config.sse.send_timeout)
        sse_sender = SseSender(sse_manager, config.sse.send_timeout, config.sse.max_send_failures)
        sse_handler = SseHandler(sse_manager, config.sse, sse_sender)
    # yudao.websocket.enable 默认开启，单节点（sender-type=local）
    ws_sessions = SessionManager()
    ws_sender = WebSocketSender(ws_sessions)
    ws_handler = WebSocketHandler(ws_sessions, [DemoListener(ws_sender)])

    async def close_long_connections() -> None:
        """停机的第一步（先于 HTTP 服务等待在途请求）：向 SSE 长连接发 close SHUTDOWN 并结束响应，WebSocket 会话以
        1001 关闭。"""
        try:
            if sse_handler is not None:
                await sse_handler.shutdown()
        finally:
            await ws_handler.shutdown()

    async def shutdown() -> None:
        """先有界地等提交后的缓存写入、删除、操作日志、后台邮件与短信发送、API 日志写入结束，再关闭 Redis 和数据库。"""
        try:
            await close_long_connections()
            await post_commit.drain(POST_COMMIT_DRAIN_SECONDS)
            if not await mails.drain(POST_COMMIT_DRAIN_SECONDS):
                logger.warning("停机时仍有邮件在发送，已取消，日志保持 INIT")
            if not await sms.drain(POST_COMMIT_DRAIN_SECONDS):
                logger.warning("停机时仍有短信在发送，已取消")
            await api_log_dispatcher.close(POST_COMMIT_DRAIN_SECONDS)
        finally:
            await resources.close()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if sse_handler is not None:
            sse_handler.start()
        yield
        await shutdown()

    app = FastAPI(
        title="yudao-server-python",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/doc.html",
        redoc_url=None,
        openapi_url="/v3/api-docs",
        # Spring 6 不匹配尾斜杠：/path/ 按不存在的路径处理，不做 307 重定向
        redirect_slashes=False,
    )
    routes = RouteGroup("/admin-api")
    tenant_router.register(routes, tenants, tenant_admin)
    auth_router.register(routes, auth)
    oauth2_client_router.register(routes, clients)
    oauth2_token_router.register(routes, tokens, auth)
    social_router.register(routes, socials)
    captcha_router.register(routes, captcha)
    dept_router.register(routes, depts)
    post_router.register(routes, posts)
    dict_router.register(routes, dicts)
    area_router.register(routes)
    permission_router.register(routes, roles, menus, permissions, grants)
    user_router.register(routes, user_admin, dicts)
    operate_log.register(routes, operate_logs)
    login_log.register(routes, login_logs)
    notice_router.register(routes, notices, ws_sender, sse_sender)
    notify_router.register(routes, notifies)
    mail_router.register(routes, mails, users)
    sms_router.register(routes, sms, users)
    config_router.register(routes, configs)
    data_source_config_router.register(routes, data_source_configs)
    codegen_router.register(routes, codegen)
    file_router.register_config(routes, file_configs)
    file_router.register_file(routes, files)
    api_log_router.register(routes, api_logs)
    job_log_router.register(routes, job_logs)
    redis_router.register(routes, redis_monitor)
    sse_router.register(routes, config.sse, sse_sender)
    app.include_router(routes.router)
    if sse_handler is not None:
        sse_handler.register(app)
    ws_handler.register(app)
    app.state.route_group = routes
    app.state.security_backend = SystemSecurityBackend(tokens, tenants, permissions)
    # 查询参数里不带时区的日期时间按服务端时区解析（与数据库连接、Java 服务端时区一致）
    app.state.time_zone = config.time_zone
    app.state.api_log_dispatcher = api_log_dispatcher
    app.state.post_commit = post_commit
    install_exception_handlers(app)
    # 由内到外：系统异常兜底 → API 日志（缓存请求体、访问日志）→ multipart 解析 → CORS
    app.add_middleware(SystemExceptionMiddleware)
    app.add_middleware(ApiLogMiddleware, config=ApiLogConfig(api_log_dispatcher, config.access_log_enable))
    app.add_middleware(MultipartMiddleware)
    app.add_middleware(CorsMiddleware)
    app.state.shutdown = shutdown
    app.state.close_long_connections = close_long_connections
    app.state.sse_handler = sse_handler
    app.state.ws_handler = ws_handler
    return app


async def open_resources(config: Config) -> Resources:
    database = Database.connect(config.database_url, config.time_zone, config.max_open_conns)
    redis = redis_support.connect(config.redis_url)
    try:
        async with database.session() as session:
            await check_columns(session, {**required_columns(), **infra_required_columns()})
        await redis.ping()
    except BaseException:
        await redis.aclose()
        await database.dispose()
        raise
    return Resources(database, redis)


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


class _Server(uvicorn.Server):
    """停机时先结束长连接，再按 uvicorn 的顺序停止接收、等待在途请求（timeout_graceful_shutdown）与应用关闭；
    否则 SSE 长连接会一直占住优雅停机的等待（Java 的 SseHeartbeatScheduler 是 SmartLifecycle，先于 Web 服务停止）。"""

    def __init__(self, config: uvicorn.Config, before_shutdown: Callable[[], Awaitable[None]]) -> None:
        super().__init__(config)
        self._before_shutdown = before_shutdown

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        try:
            await self._before_shutdown()
        except Exception:
            logger.exception("停机时关闭长连接失败")
        await super().shutdown(sockets)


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
        ws="wsproto",
        ws_max_size=MAX_FRAME_BYTES,
        ws_per_message_deflate=True,
        lifespan="on",
        access_log=False,
        log_config=None,
        server_header=False,
        timeout_graceful_shutdown=30,
    )
    server = _Server(uvicorn_config, app.state.close_long_connections)
    logging.getLogger(STARTUP_LOGGER).info("开始监听", extra={"addr": addr})
    try:
        await server.serve(sockets=[sock])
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
