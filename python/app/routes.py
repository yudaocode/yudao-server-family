"""路由注册：`/admin-api` 路由组按模块登记接口，再挂载 SSE 连接与 WebSocket 路由。"""

from __future__ import annotations

from fastapi import FastAPI

from app.assembly import Services
from app.config import Config
from app.framework.web.routing import RouteGroup
from app.infra.codegen import router as codegen_router
from app.infra.config import router as config_router
from app.infra.datasource import router as data_source_config_router
from app.infra.file import router as file_router
from app.infra.job import log as job_log_router
from app.infra.job import router as job_router
from app.infra.logger import router as api_log_router
from app.infra.redis import router as redis_router
from app.infra.sse import router as sse_router
from app.system.auth import router as auth_router
from app.system.captcha import router as captcha_router
from app.system.dept import router as dept_router
from app.system.dict import router as dict_router
from app.system.ip import router as area_router
from app.system.logger import login_log, operate_log
from app.system.mail import router as mail_router
from app.system.notice import router as notice_router
from app.system.notify import router as notify_router
from app.system.oauth2 import client_router as oauth2_client_router
from app.system.oauth2 import token_router as oauth2_token_router
from app.system.permission import router as permission_router
from app.system.post import router as post_router
from app.system.sms import router as sms_router
from app.system.social import router as social_router
from app.system.tenant import router as tenant_router
from app.system.user import router as user_router


def register_routes(app: FastAPI, services: Services, config: Config) -> RouteGroup:
    """登记全部管理端接口并挂到 app 上，返回 `/admin-api` 路由组（API 日志按它查处理器元数据）。"""
    s = services
    routes = RouteGroup("/admin-api")
    tenant_router.register(routes, s.tenants, s.tenant_admin, s.dicts)
    auth_router.register(routes, s.auth)
    oauth2_client_router.register(routes, s.clients)
    oauth2_token_router.register(routes, s.tokens, s.auth)
    social_router.register(routes, s.socials)
    captcha_router.register(routes, s.captcha)
    dept_router.register(routes, s.depts)
    post_router.register(routes, s.posts, s.dicts)
    dict_router.register(routes, s.dicts)
    area_router.register(routes)
    permission_router.register(routes, s.roles, s.menus, s.permissions, s.grants, s.dicts)
    user_router.register(routes, s.user_admin, s.dicts)
    operate_log.register(routes, s.operate_logs)
    login_log.register(routes, s.login_logs, s.dicts)
    notice_router.register(routes, s.notices, s.ws_sender, s.sse_sender)
    notify_router.register(routes, s.notifies)
    mail_router.register(routes, s.mails, s.users)
    sms_router.register(routes, s.sms, s.users, s.dicts)
    config_router.register(routes, s.configs, s.dicts)
    data_source_config_router.register(routes, s.data_source_configs)
    codegen_router.register(routes, s.codegen)
    file_router.register_config(routes, s.file_configs)
    file_router.register_file(routes, s.files)
    api_log_router.register(routes, s.api_logs, s.dicts)
    job_router.register(routes, s.jobs, s.dicts)
    job_log_router.register(routes, s.job_logs, s.dicts)
    redis_router.register(routes, s.redis_monitor)
    sse_router.register(routes, config.sse, s.sse_sender, config.ws_enable)
    app.include_router(routes.router)
    # 用户 App 接口（/app-api）
    app_routes = RouteGroup("/app-api")
    area_router.register_app(app_routes)
    dict_router.register_app(app_routes, s.dicts)
    tenant_router.register_app(app_routes, s.tenants)
    # 未匹配方法的请求也按完整路径查找 @TenantIgnore。
    routes.tenant_ignore_paths.extend(app_routes.tenant_ignore_paths)
    routes.models.update(app_routes.models)
    app.include_router(app_routes.router)
    if s.sse_handler is not None:
        s.sse_handler.register(app)
    if config.ws_enable:
        s.ws_handler.register(app)
    return routes
