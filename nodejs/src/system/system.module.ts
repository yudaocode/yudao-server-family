/**
 * System 模块：控制器、服务与 repository 的装配。数据源、Redis、时钟、验证码引擎等由 app.module 的核心模块全局提供。
 */
import { Module } from '@nestjs/common';

import { REDIS_CLIENT, type RedisClient } from '../framework/redis/redis.js';

import { AuthQrcodeService } from './auth/auth-qrcode.service.js';
import { AuthController } from './auth/auth.controller.js';
import { AuthService } from './auth/auth.service.js';
import { CaptchaController } from './captcha/captcha.controller.js';
import { DeptController } from './dept/dept.controller.js';
import { DeptRepository } from './dept/dept.repository.js';
import { DeptService } from './dept/dept.service.js';
import { DictController } from './dict/dict.controller.js';
import { DictRepository } from './dict/dict.repository.js';
import { DictService } from './dict/dict.service.js';
import { AreaController } from './ip/area.controller.js';
import { LoginLogController } from './logger/login-log.controller.js';
import { LoginLogService } from './logger/login-log.service.js';
import { OperateLogController } from './logger/operate-log.controller.js';
import { OperateLogService } from './logger/operate-log.service.js';
import { MailAccountController, MailLogController, MailTemplateController } from './mail/mail.controller.js';
import { MailRepository } from './mail/mail.repository.js';
import { MAIL_SMTP_OPTIONS, MailService } from './mail/mail.service.js';
import { NoticeController } from './notice/notice.controller.js';
import { NoticeRepository } from './notice/notice.repository.js';
import { NoticeService } from './notice/notice.service.js';
import { NotifyMessageController } from './notify/notify-message.controller.js';
import { NotifyMessageRepository } from './notify/notify-message.repository.js';
import { NotifyMessageService } from './notify/notify-message.service.js';
import { NotifySendService } from './notify/notify-send.service.js';
import { NotifyTemplateController } from './notify/notify-template.controller.js';
import { NotifyTemplateRepository } from './notify/notify-template.repository.js';
import { SystemJobHandlers } from './job/system-job.handlers.js';
import { NotifyTemplateService } from './notify/notify-template.service.js';
import { OAuth2ClientController } from './oauth2/oauth2-client.controller.js';
import { OAuth2ClientRepository } from './oauth2/oauth2-client.repository.js';
import { OAuth2ClientService } from './oauth2/oauth2-client.service.js';
import { OAuth2TokenController } from './oauth2/oauth2-token.controller.js';
import { OAuth2TokenRepository } from './oauth2/oauth2-token.repository.js';
import { OAuth2TokenService } from './oauth2/oauth2-token.service.js';
import { MenuController } from './permission/menu.controller.js';
import { MenuRepository } from './permission/menu.repository.js';
import { MenuService } from './permission/menu.service.js';
import { PermissionController } from './permission/permission.controller.js';
import { PermissionRepository } from './permission/permission.repository.js';
import { PermissionService } from './permission/permission.service.js';
import { RoleController } from './permission/role.controller.js';
import { RoleRepository } from './permission/role.repository.js';
import { RoleService } from './permission/role.service.js';
import { PostController } from './post/post.controller.js';
import { PostRepository } from './post/post.repository.js';
import { PostService } from './post/post.service.js';
import { SystemSecurityBackend } from './security/system-security.backend.js';
import { SmsCallbackController, SmsChannelController, SmsLogController, SmsTemplateController } from './sms/sms.controller.js';
import { SmsRepository } from './sms/sms.repository.js';
import { SMS_CLIENT_OPTIONS, SmsService } from './sms/sms.service.js';
import { SmsCodeService } from './sms/sms-code.service.js';
import { SocialClient } from './social/provider/client.js';
import { RedisStateStore } from './social/provider/state.js';
import { SocialClientController } from './social/social-client.controller.js';
import { SocialUserController } from './social/social-user.controller.js';
import { SocialRepository } from './social/social.repository.js';
import { SOCIAL_API_BASE_OVERRIDE, SOCIAL_PLATFORM, SocialService } from './social/social.service.js';
import { TenantController } from './tenant/tenant.controller.js';
import { TenantAdminRepository } from './tenant/tenant-admin.repository.js';
import { TenantAdminService } from './tenant/tenant-admin.service.js';
import { TenantPackageController } from './tenant/tenant-package.controller.js';
import { TenantRepository } from './tenant/tenant.repository.js';
import { TenantService } from './tenant/tenant.service.js';
import { AdminUserRepository } from './user/admin-user.repository.js';
import { AdminUserService } from './user/admin-user.service.js';
import { UserController } from './user/user.controller.js';
import { UserProfileController } from './user/user-profile.controller.js';
import { UserRepository } from './user/user.repository.js';
import { UserService } from './user/user.service.js';

@Module({
  controllers: [
    AreaController,
    AuthController,
    CaptchaController,
    DeptController,
    DictController,
    LoginLogController,
    MailAccountController,
    MailLogController,
    MailTemplateController,
    MenuController,
    NoticeController,
    NotifyMessageController,
    NotifyTemplateController,
    OAuth2ClientController,
    OAuth2TokenController,
    OperateLogController,
    PermissionController,
    PostController,
    RoleController,
    SmsCallbackController,
    SmsChannelController,
    SmsLogController,
    SmsTemplateController,
    SocialClientController,
    SocialUserController,
    TenantController,
    TenantPackageController,
    UserController,
    UserProfileController,
  ],
  providers: [
    AdminUserRepository,
    AdminUserService,
    AuthQrcodeService,
    AuthService,
    DeptRepository,
    DeptService,
    DictRepository,
    DictService,
    LoginLogService,
    MailRepository,
    MailService,
    // SMTP 用生产配置（系统信任库、本机主机名）
    { provide: MAIL_SMTP_OPTIONS, useValue: {} },
    MenuRepository,
    MenuService,
    NoticeRepository,
    NoticeService,
    NotifyMessageRepository,
    NotifyMessageService,
    NotifySendService,
    NotifyTemplateRepository,
    NotifyTemplateService,
    OAuth2ClientRepository,
    OAuth2ClientService,
    OAuth2TokenRepository,
    OAuth2TokenService,
    OperateLogService,
    PermissionRepository,
    PermissionService,
    PostRepository,
    PostService,
    RoleRepository,
    RoleService,
    SmsCodeService,
    SmsRepository,
    SmsService,
    // 渠道客户端用生产配置（node:http 传输、真实地址），回调时间按服务时区
    { provide: SMS_CLIENT_OPTIONS, useValue: {} },
    SocialRepository,
    SocialService,
    {
      provide: SOCIAL_PLATFORM,
      useFactory: (redis: RedisClient, baseOverride: string) =>
        new SocialClient({ state: new RedisStateStore(redis), baseOverride }),
      inject: [REDIS_CLIENT, SOCIAL_API_BASE_OVERRIDE],
    },
    SystemJobHandlers,
    SystemSecurityBackend,
    TenantAdminRepository,
    TenantAdminService,
    TenantRepository,
    TenantService,
    UserRepository,
    UserService,
  ],
  exports: [DictService, SystemSecurityBackend],
})
export class SystemModule {}
