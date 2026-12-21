"""启动装配：按依赖顺序构造 system、infra 的 service 与 SSE、WebSocket 推送，结果放进 `Services`。

system 与 infra 之间的调用只在这里接上（如注册开关经参数配置读取），模块之间不互相导入。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import partial

from app.config import Config
from app.framework import redis as redis_support
from app.framework.apilog.dispatcher import ApiLogDispatcher
from app.framework.captcha.engine import CaptchaEngine
from app.framework.job import Scheduler
from app.framework.job.cluster import JobCluster
from app.framework.operatelog import PostCommitLogWriter
from app.framework.sse.handler import SseHandler
from app.framework.sse.manager import Manager as SseManager
from app.framework.sse.sender import SseSender
from app.framework.tasks import PostCommitTasks
from app.framework.websocket.handler import WebSocketHandler
from app.framework.websocket.message_bus import MessageBus
from app.framework.websocket.sender import WebSocketSender
from app.framework.websocket.session import SessionManager
from app.infra.codegen.service import CodegenService
from app.infra.config.service import ConfigService
from app.infra.datasource.service import DataSourceConfigService
from app.infra.file.config_service import FileConfigService
from app.infra.file.service import FileService
from app.infra.job.clean import clean_handlers
from app.infra.job.log import JobLogService
from app.infra.job.service import JobService
from app.infra.logger.clean import clean_access_log, clean_error_log
from app.infra.logger.service import ApiLogService
from app.infra.redis.monitor import RedisMonitorService
from app.infra.websocket.demo import DemoListener
from app.lifecycle import Resources
from app.system.auth.qrcode import AuthQrcodeService
from app.system.auth.service import AdminAuthService
from app.system.dept.service import DeptService
from app.system.dict.service import DictService
from app.system.job import system_handlers
from app.system.logger.login_log import LoginLogService
from app.system.logger.operate_log import OperateLogService
from app.system.mail.service import MailService
from app.system.notice.service import NoticeService
from app.system.notify.service import NotifyService
from app.system.oauth2.client_service import OAuth2ClientService
from app.system.oauth2.token_service import OAuth2TokenService
from app.system.permission.grant import PermissionGrantService
from app.system.permission.menu import MenuService
from app.system.permission.role import RoleService
from app.system.permission.service import PermissionService
from app.system.post.service import PostService
from app.system.sms.code import SmsCodeConfig, SmsCodeService
from app.system.sms.service import SmsService
from app.system.social.provider import RedisStateStore, SocialPlatform
from app.system.social.service import SocialService
from app.system.tenant.admin import TenantAdminService
from app.system.tenant.service import TenantService
from app.system.user.admin import UserAdminService
from app.system.user.service import AdminUserService

logger = logging.getLogger(__name__)


@dataclass
class Services:
    """装配结果：路由注册、停机与 `app.state` 用到的 service 与推送组件。"""

    tenants: TenantService
    users: AdminUserService
    depts: DeptService
    posts: PostService
    dicts: DictService
    configs: ConfigService
    data_source_configs: DataSourceConfigService
    codegen: CodegenService
    file_configs: FileConfigService
    files: FileService
    permissions: PermissionService
    grants: PermissionGrantService
    operate_logs: OperateLogService
    clients: OAuth2ClientService
    tokens: OAuth2TokenService
    post_commit: PostCommitTasks
    roles: RoleService
    menus: MenuService
    login_logs: LoginLogService
    captcha: CaptchaEngine
    auth: AdminAuthService
    socials: SocialService
    user_admin: UserAdminService
    sms: SmsService
    tenant_admin: TenantAdminService
    api_logs: ApiLogService
    job_logs: JobLogService
    scheduler: Scheduler
    jobs: JobService
    api_log_dispatcher: ApiLogDispatcher
    notices: NoticeService
    notifies: NotifyService
    mails: MailService
    redis_monitor: RedisMonitorService
    sse_sender: SseSender | None
    sse_handler: SseHandler | None
    ws_sender: WebSocketSender
    ws_handler: WebSocketHandler


def build_services(config: Config, resources: Resources) -> Services:
    """构造全部 service；resources 由调用方创建并负责关闭。"""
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
    # 调度器：处理器按 Bean 名登记（system 的 tokenCleanJob、demoJob，infra 的三个清理任务），
    # 执行日志写 infra_job_log
    scheduler = Scheduler(
        [
            *system_handlers(database),
            *clean_handlers(
                job_logs.clean_job_log, partial(clean_access_log, database), partial(clean_error_log, database)
            ),
        ],
        job_logs,
        config.time_zone,
    )
    jobs = JobService(database, scheduler, post_commit)
    if config.job_cluster_enable:
        scheduler.cluster = JobCluster(redis, jobs.current, jobs.refresh)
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
        sse_sender = SseSender(
            sse_manager,
            config.sse.send_timeout,
            config.sse.max_send_failures,
            MessageBus(config.sse_bus, True) if config.sse_bus else None,
        )
        sse_handler = SseHandler(sse_manager, config.sse, sse_sender)
    # yudao.websocket.enable 默认开启，默认本地投递
    ws_sessions = SessionManager()
    ws_sender = WebSocketSender(ws_sessions, MessageBus(config.ws_bus, False) if config.ws_bus else None)
    ws_handler = WebSocketHandler(ws_sessions, [DemoListener(ws_sender)])
    return Services(
        tenants=tenants,
        users=users,
        depts=depts,
        posts=posts,
        dicts=dicts,
        configs=configs,
        data_source_configs=data_source_configs,
        codegen=codegen,
        file_configs=file_configs,
        files=files,
        permissions=permissions,
        grants=grants,
        operate_logs=operate_logs,
        clients=clients,
        tokens=tokens,
        post_commit=post_commit,
        roles=roles,
        menus=menus,
        login_logs=login_logs,
        captcha=captcha,
        auth=auth,
        socials=socials,
        user_admin=user_admin,
        sms=sms,
        tenant_admin=tenant_admin,
        api_logs=api_logs,
        job_logs=job_logs,
        scheduler=scheduler,
        jobs=jobs,
        api_log_dispatcher=api_log_dispatcher,
        notices=notices,
        notifies=notifies,
        mails=mails,
        redis_monitor=redis_monitor,
        sse_sender=sse_sender,
        sse_handler=sse_handler,
        ws_sender=ws_sender,
        ws_handler=ws_handler,
    )
