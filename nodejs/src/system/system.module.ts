/**
 * System 模块：控制器、服务与 repository 的装配。数据源、Redis、时钟、验证码引擎等由 app.module 的核心模块全局提供。
 */
import { Module } from '@nestjs/common';

import { AuthController } from './auth/auth.controller.js';
import { AuthService } from './auth/auth.service.js';
import { CaptchaController } from './captcha/captcha.controller.js';
import { LoginLogService } from './logger/login-log.service.js';
import { OAuth2ClientService } from './oauth2/oauth2-client.service.js';
import { OAuth2TokenRepository } from './oauth2/oauth2-token.repository.js';
import { OAuth2TokenService } from './oauth2/oauth2-token.service.js';
import { PermissionRepository } from './permission/permission.repository.js';
import { PermissionService } from './permission/permission.service.js';
import { SystemSecurityBackend } from './security/system-security.backend.js';
import { TenantController } from './tenant/tenant.controller.js';
import { TenantRepository } from './tenant/tenant.repository.js';
import { TenantService } from './tenant/tenant.service.js';
import { UserRepository } from './user/user.repository.js';
import { UserService } from './user/user.service.js';

@Module({
  controllers: [AuthController, CaptchaController, TenantController],
  providers: [
    AuthService,
    LoginLogService,
    OAuth2ClientService,
    OAuth2TokenRepository,
    OAuth2TokenService,
    PermissionRepository,
    PermissionService,
    SystemSecurityBackend,
    TenantRepository,
    TenantService,
    UserRepository,
    UserService,
  ],
  exports: [SystemSecurityBackend],
})
export class SystemModule {}
