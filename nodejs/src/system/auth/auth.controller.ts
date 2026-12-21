import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import { isBlank } from '../../framework/common/util/string/string.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, PERMIT_ALL, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { AuthSocialLoginReqVO } from '../social/social.dto.js';
import { type AuthQrcodeCreateRespVO, AuthQrcodeService } from './auth-qrcode.service.js';
import {
  AuthLoginReqVO,
  type AuthLoginRespVO,
  type AuthPermissionInfoRespVO,
  AuthQrcodeConfirmReqVO,
  AuthQrcodePollReqVO,
  type AuthQrcodePollRespVO,
  AuthRegisterReqVO,
  AuthResetPasswordReqVO,
  AuthSmsLoginReqVO,
  AuthSmsSendReqVO,
} from './auth.dto.js';
import { AuthResponse } from './auth.openapi.js';
import { AuthService } from './auth.service.js';

/** AuthController 类上没有 @TenantIgnore：免登录接口也要求租户。 */
@Controller()
export class AuthController {
  constructor(
    @Inject(AuthService) private readonly auth: AuthService,
    @Inject(AuthQrcodeService) private readonly qrcodes: AuthQrcodeService,
  ) {}

  /** 使用账号密码登录。Java：AuthController#login，@PermitAll。 */
  @ApiBody({ type: AuthLoginReqVO })
  @AuthResponse('tokens')
  @Route('POST', '/system/auth/login', PERMIT_ALL)
  async login(
    @Ctx() ctx: WebContext,
    @JsonBody(AuthLoginReqVO) body: AuthLoginReqVO,
  ): Promise<CommonResult<AuthLoginRespVO>> {
    const scope = await ctx.tenantScope();
    return success(await this.auth.login(scope, ctx.client(), body));
  }

  /** 登出系统，令牌不存在也返回 true。令牌取自 Authorization 请求头或 token 参数。Java：AuthController#logout。 */
  @ApiQuery({ name: 'token', type: 'string', required: false })
  @AuthResponse('done')
  @Route('POST', '/system/auth/logout', PERMIT_ALL)
  async logout(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const accessToken = ctx.accessToken();
    if (!isBlank(accessToken)) {
      const scope = await ctx.tenantScope();
      await this.auth.logout(scope, ctx.client(), accessToken);
    }
    return success(true);
  }

  /** 刷新令牌，refreshToken 可放查询串或表单。Java：AuthController#refreshToken，@PermitAll。 */
  @ApiQuery({ name: 'refreshToken', type: 'string' })
  @AuthResponse('tokens')
  @Route('POST', '/system/auth/refresh-token', PERMIT_ALL)
  async refreshToken(@Ctx() ctx: WebContext): Promise<CommonResult<AuthLoginRespVO>> {
    const refreshToken = ctx.requiredString('refreshToken');
    const scope = await ctx.tenantScope();
    return success(await this.auth.refreshToken(scope, ctx.client(), refreshToken));
  }

  /** 社交授权的跳转地址。Java：AuthController#socialLogin，@PermitAll；type、redirectUri 都必填。 */
  @ApiQuery({ name: 'type', type: 'integer' })
  @ApiQuery({ name: 'redirectUri', type: 'string' })
  @AuthResponse('redirect')
  @Route('GET', '/system/auth/social-auth-redirect', PERMIT_ALL)
  async socialAuthRedirect(@Ctx() ctx: WebContext): Promise<CommonResult<string>> {
    const type = ctx.requiredInt('type');
    const redirectUri = ctx.requiredString('redirectUri');
    const scope = await ctx.tenantScope();
    return success(await this.auth.socialAuthorizeUrl(scope, type, redirectUri));
  }

  /** 社交快捷登录，使用 code 授权码。Java：AuthController#socialQuickLogin，@PermitAll。 */
  @ApiBody({ type: AuthSocialLoginReqVO })
  @AuthResponse('tokens')
  @Route('POST', '/system/auth/social-login', PERMIT_ALL)
  async socialLogin(
    @Ctx() ctx: WebContext,
    @JsonBody(AuthSocialLoginReqVO) body: AuthSocialLoginReqVO,
  ): Promise<CommonResult<AuthLoginRespVO>> {
    const scope = await ctx.tenantScope();
    return success(await this.auth.socialLogin(scope, ctx.client(), body));
  }

  /** 使用短信验证码登录。Java：AuthController#smsLogin，@PermitAll。 */
  @ApiBody({ type: AuthSmsLoginReqVO })
  @AuthResponse('tokens')
  @Route('POST', '/system/auth/sms-login', PERMIT_ALL)
  async smsLogin(@Ctx() ctx: WebContext, @JsonBody(AuthSmsLoginReqVO) body: AuthSmsLoginReqVO): Promise<CommonResult<AuthLoginRespVO>> {
    const scope = await ctx.tenantScope();
    return success(await this.auth.smsLogin(scope, ctx.client(), body));
  }

  /** 发送手机验证码。Java：AuthController#sendLoginSmsCode，@PermitAll。 */
  @ApiBody({ type: AuthSmsSendReqVO })
  @AuthResponse('done')
  @Route('POST', '/system/auth/send-sms-code', PERMIT_ALL)
  async sendSmsCode(@Ctx() ctx: WebContext, @JsonBody(AuthSmsSendReqVO) body: AuthSmsSendReqVO): Promise<CommonResult<boolean>> {
    const scope = await ctx.tenantScope();
    await this.auth.sendSmsCode(scope, ctx.client(), body);
    return success(true);
  }

  /** 重置密码。Java：AuthController#resetPassword，@PermitAll。 */
  @ApiBody({ type: AuthResetPasswordReqVO })
  @AuthResponse('done')
  @Route('POST', '/system/auth/reset-password', PERMIT_ALL)
  async resetPassword(
    @Ctx() ctx: WebContext,
    @JsonBody(AuthResetPasswordReqVO) body: AuthResetPasswordReqVO,
  ): Promise<CommonResult<boolean>> {
    const scope = await ctx.tenantScope();
    await this.auth.resetPassword(scope, ctx.client(), ctx.operateRequest(), body);
    return success(true);
  }

  /** 注册用户。Java：AuthController#register，@PermitAll；请求带有效令牌时，审计字段记该用户。 */
  @ApiBody({ type: AuthRegisterReqVO })
  @AuthResponse('tokens')
  @Route('POST', '/system/auth/register', PERMIT_ALL)
  async register(@Ctx() ctx: WebContext, @JsonBody(AuthRegisterReqVO) body: AuthRegisterReqVO): Promise<CommonResult<AuthLoginRespVO>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    return success(await this.auth.register(ts, ds, ctx.client(), body));
  }

  /** 生成扫码登录二维码。Java：AuthController#createAuthQrcode，@PermitAll，访问日志不记请求与响应。 */
  @AuthResponse('qrcode')
  @Route('POST', '/system/auth/create-qrcode', PERMIT_ALL)
  async createQrcode(@Ctx() ctx: WebContext): Promise<CommonResult<AuthQrcodeCreateRespVO>> {
    const scope = await ctx.tenantScope();
    return success(await this.qrcodes.createAuthQrcode(scope));
  }

  /** 手机确认扫码登录，要求登录。Java：AuthController#confirmAuthQrcode。 */
  @ApiBody({ type: AuthQrcodeConfirmReqVO })
  @AuthResponse('done')
  @Route('POST', '/system/auth/confirm-qrcode', AUTHENTICATED)
  async confirmQrcode(
    @Ctx() ctx: WebContext,
    @JsonBody(AuthQrcodeConfirmReqVO) body: AuthQrcodeConfirmReqVO,
  ): Promise<CommonResult<boolean>> {
    const scope = await ctx.tenantScope();
    // 字段校验已保证 qrcodeId 非空
    await this.qrcodes.confirmAuthQrcode(scope, body.qrcodeId ?? '', ctx.requireLoginUser().id);
    return success(true);
  }

  /** 电脑轮询领取扫码登录结果。Java：AuthController#qrcodeLogin，@PermitAll，访问日志不记请求与响应。 */
  @ApiBody({ type: AuthQrcodePollReqVO })
  @AuthResponse('poll')
  @Route('POST', '/system/auth/qrcode-login', PERMIT_ALL)
  async qrcodeLogin(
    @Ctx() ctx: WebContext,
    @JsonBody(AuthQrcodePollReqVO) body: AuthQrcodePollReqVO,
  ): Promise<CommonResult<AuthQrcodePollRespVO>> {
    const scope = await ctx.tenantScope();
    return success(await this.auth.qrcodeLogin(scope, ctx.client(), body));
  }

  /** 获取登录用户的权限信息，用户不存在时 data 为 null。Java：AuthController#getPermissionInfo。 */
  @AuthResponse('permission')
  @Route('GET', '/system/auth/get-permission-info', AUTHENTICATED)
  async getPermissionInfo(@Ctx() ctx: WebContext): Promise<CommonResult<AuthPermissionInfoRespVO | null>> {
    const scope = await ctx.tenantScope();
    return success(await this.auth.getPermissionInfo(scope, ctx.requireLoginUser().id));
  }
}
