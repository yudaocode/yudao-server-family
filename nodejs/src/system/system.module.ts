/**
 * System 模块：控制器、服务与 repository 的装配。数据源、Redis、时钟、验证码引擎等由 app.module 的核心模块全局提供。
 */
import { Module } from '@nestjs/common';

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
import { OAuth2ApproveRepository } from './oauth2/oauth2-approve.repository.js';
import { OAuth2ApproveService } from './oauth2/oauth2-approve.service.js';
import { OAuth2ClientController } from './oauth2/oauth2-client.controller.js';
import { OAuth2ClientRepository } from './oauth2/oauth2-client.repository.js';
import { OAuth2ClientService } from './oauth2/oauth2-client.service.js';
import { OAuth2CodeRepository } from './oauth2/oauth2-code.repository.js';
import { OAuth2CodeService } from './oauth2/oauth2-code.service.js';
import { OAuth2GrantService } from './oauth2/oauth2-grant.service.js';
import { OAuth2OpenClientService } from './oauth2/oauth2-open-client.service.js';
import { OAuth2OpenController } from './oauth2/oauth2-open.controller.js';
import { OAuth2OpenService } from './oauth2/oauth2-open.service.js';
import { OAuth2UserController } from './oauth2/oauth2-user.controller.js';
import { OAuth2UserService } from './oauth2/oauth2-user.service.js';
import { OAuth2TokenController } from './oauth2/oauth2-token.controller.js';
import { OAuth2TokenRepository } from './oauth2/oauth2-token.repository.js';
import { OAuth2TokenService } from './oauth2/oauth2-token.service.js';
import { MenuController } from './menu/menu.controller.js';
import { MenuRepository } from './menu/menu.repository.js';
import { MenuService } from './menu/menu.service.js';
import { PermissionController } from './grant/permission.controller.js';
import { PermissionRepository } from './grant/permission.repository.js';
import { PermissionService } from './grant/permission.service.js';
import { RoleController } from './role/role.controller.js';
import { RoleRepository } from './role/role.repository.js';
import { RoleService } from './role/role.service.js';
import { PostController } from './post/post.controller.js';
import { PostRepository } from './post/post.repository.js';
import { PostService } from './post/post.service.js';
import { SystemSecurityBackend } from './security/system-security.backend.js';
import { SmsCallbackController, SmsChannelController, SmsLogController, SmsTemplateController } from './sms/sms.controller.js';
import { SmsRepository } from './sms/sms.repository.js';
import { SMS_CLIENT_OPTIONS, SmsService } from './sms/sms.service.js';
import { SmsCodeService } from './sms/code/sms-code.service.js';
import { SocialClientSubscribeController } from './social/social-client-subscribe.controller.js';
import { SocialClientController } from './social/social-client.controller.js';
import { socialPlatformProvider } from './social/social-platform.provider.js';
import { SocialUserController } from './social/social-user.controller.js';
import { SocialWxaRepository } from './social/social-wxa.repository.js';
import { SocialWxaService } from './social/social-wxa.service.js';
import { wxaClientProvider, wxaOptionsProvider } from './social/social-wxa.provider.js';
import { SocialRepository } from './social/social.repository.js';
import { SocialService } from './social/social.service.js';
import { TenantController } from './tenant/tenant.controller.js';
import { TenantAdminRepository } from './tenant/tenant-admin.repository.js';
import { TenantAdminService } from './tenant/tenant-admin.service.js';
import { TenantPackageController } from './tenant/tenant-package.controller.js';
import { TenantRepository } from './tenant/tenant.repository.js';
import { TenantService } from './tenant/tenant.service.js';
import { AdminUserRepository } from './user/admin-user.repository.js';
import { AdminUserService } from './user/admin-user.service.js';
import { UserController } from './user/user.controller.js';
import { UserImportService } from './user/user-import.service.js';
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
    OAuth2OpenController,
    OAuth2TokenController,
    OAuth2UserController,
    OperateLogController,
    PermissionController,
    PostController,
    RoleController,
    SmsCallbackController,
    SmsChannelController,
    SmsLogController,
    SmsTemplateController,
    SocialClientController,
    SocialClientSubscribeController,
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
    OAuth2ApproveRepository,
    OAuth2ApproveService,
    OAuth2ClientRepository,
    OAuth2ClientService,
    OAuth2CodeRepository,
    OAuth2CodeService,
    OAuth2GrantService,
    OAuth2OpenClientService,
    OAuth2OpenService,
    OAuth2TokenRepository,
    OAuth2TokenService,
    OAuth2UserService,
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
    SocialWxaRepository,
    SocialWxaService,
    socialPlatformProvider,
    wxaClientProvider,
    wxaOptionsProvider,
    SystemJobHandlers,
    SystemSecurityBackend,
    TenantAdminRepository,
    TenantAdminService,
    TenantRepository,
    TenantService,
    UserImportService,
    UserRepository,
    UserService,
  ],
  exports: [DictService, SystemSecurityBackend],
})
export class SystemModule {}
