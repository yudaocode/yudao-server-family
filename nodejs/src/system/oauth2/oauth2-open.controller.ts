import { ApiBasicAuth, ApiQuery, ApiSecurity } from '@nestjs/swagger';
import { Controller, Inject, Req } from '@nestjs/common';
import type { Request } from 'express';

import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { missingParam } from '../../framework/common/exception/service-exception.js';
import { parameter } from '../../framework/web/binding/params.js';
import { AUTHENTICATED, PERMIT_ALL, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import type {
  OAuth2OpenAccessTokenRespVO,
  OAuth2OpenAuthorizeInfoRespVO,
  OAuth2OpenCheckTokenRespVO,
} from './oauth2-open.dto.js';
import { OAuth2OpenService } from './oauth2-open.service.js';
import { obtainBasicAuthorization } from './oauth2-utils.js';

@Controller()
export class OAuth2OpenController {
  constructor(@Inject(OAuth2OpenService) private readonly open: OAuth2OpenService) {}

  /** 客户端凭据：Authorization 头的 Basic，或 client_id、client_secret 参数（HttpUtils#obtainBasicAuthorization）。 */
  private basic(request: Request): [string, string] | null {
    const header = request.headers.authorization;
    return obtainBasicAuthorization(header ?? null, (name) => parameter(request, name));
  }

  /** 获得访问令牌（authorization_code、password、refresh_token、client_credentials）。Java：postAccessToken，@PermitAll，访问日志不记 code。 */
  @ApiBasicAuth()
  @ApiSecurity({ clientId: [], clientSecret: [] })
  @ApiQuery({ name: 'grant_type', type: 'string' })
  @ApiQuery({ name: 'code', type: 'string', required: false })
  @ApiQuery({ name: 'redirect_uri', type: 'string', required: false })
  @ApiQuery({ name: 'state', type: 'string', required: false })
  @ApiQuery({ name: 'username', type: 'string', required: false })
  @ApiQuery({ name: 'password', type: 'string', required: false })
  @ApiQuery({ name: 'scope', type: 'string', required: false })
  @ApiQuery({ name: 'refresh_token', type: 'string', required: false })
  @ApiQuery({ name: 'client_id', type: 'string', required: false })
  @ApiQuery({ name: 'client_secret', type: 'string', required: false })
  @Route('POST', '/system/oauth2/token', PERMIT_ALL)
  async postAccessToken(@Ctx() ctx: WebContext, @Req() request: Request): Promise<CommonResult<OAuth2OpenAccessTokenRespVO>> {
    const grantType = ctx.requiredString('grant_type');
    const code = ctx.optionalString('code');
    const redirectUri = ctx.optionalString('redirect_uri');
    const state = ctx.optionalString('state');
    const username = ctx.optionalString('username');
    const password = ctx.optionalString('password');
    const scopeParam = ctx.optionalString('scope');
    const refreshToken = ctx.optionalString('refresh_token');
    const scope = await ctx.tenantScope();
    return success(
      await this.open.postAccessToken(scope, ctx.client(), this.basic(request), {
        grantType,
        code,
        redirectUri,
        state,
        username,
        password,
        scope: scopeParam,
        refreshToken,
      }),
    );
  }

  /** 删除访问令牌。Java：revokeToken，@PermitAll；令牌不存在或不属于该客户端为 false。 */
  @ApiBasicAuth()
  @ApiSecurity({ clientId: [], clientSecret: [] })
  @ApiQuery({ name: 'token', type: 'string' })
  @ApiQuery({ name: 'client_id', type: 'string', required: false })
  @ApiQuery({ name: 'client_secret', type: 'string', required: false })
  @Route('DELETE', '/system/oauth2/token', PERMIT_ALL)
  async revokeToken(@Ctx() ctx: WebContext, @Req() request: Request): Promise<CommonResult<boolean>> {
    const token = ctx.requiredString('token');
    const scope = await ctx.tenantScope();
    return success(await this.open.revokeToken(scope, ctx.client().operator, this.basic(request), token));
  }

  /** 校验访问令牌。Java：checkToken，@PermitAll。 */
  @ApiBasicAuth()
  @ApiSecurity({ clientId: [], clientSecret: [] })
  @ApiQuery({ name: 'token', type: 'string' })
  @ApiQuery({ name: 'client_id', type: 'string', required: false })
  @ApiQuery({ name: 'client_secret', type: 'string', required: false })
  @Route('POST', '/system/oauth2/check-token', PERMIT_ALL)
  async checkToken(@Ctx() ctx: WebContext, @Req() request: Request): Promise<CommonResult<OAuth2OpenCheckTokenRespVO>> {
    const token = ctx.requiredString('token');
    await ctx.tenantScope();
    return success(await this.open.checkToken(this.basic(request), token));
  }

  /** 获得授权页信息：客户端与用户已批准的 scope。Java：authorize（GET），要求登录。 */
  @ApiQuery({ name: 'clientId', type: 'string' })
  @Route('GET', '/system/oauth2/authorize', AUTHENTICATED)
  async authorize(@Ctx() ctx: WebContext): Promise<CommonResult<OAuth2OpenAuthorizeInfoRespVO>> {
    const clientId = ctx.requiredString('clientId');
    const scope = await ctx.tenantScope();
    return success(await this.open.getAuthorizeInfo(scope, ctx.requireLoginUser().id, clientId));
  }

  /** 申请授权，返回重定向地址（自动授权无法通过时 data 为 null）。Java：approveOrDeny（POST authorize），要求登录。 */
  @ApiQuery({ name: 'response_type', type: 'string' })
  @ApiQuery({ name: 'client_id', type: 'string' })
  @ApiQuery({ name: 'scope', type: 'string', required: false })
  @ApiQuery({ name: 'redirect_uri', type: 'string' })
  @ApiQuery({ name: 'auto_approve', type: 'boolean' })
  @ApiQuery({ name: 'state', type: 'string', required: false })
  @Route('POST', '/system/oauth2/authorize', AUTHENTICATED)
  async approveOrDeny(@Ctx() ctx: WebContext): Promise<CommonResult<string | null>> {
    const responseType = ctx.requiredString('response_type');
    const clientId = ctx.requiredString('client_id');
    const scopeParam = ctx.optionalString('scope');
    const redirectUri = ctx.requiredString('redirect_uri');
    const autoApprove = ctx.optionalBool('auto_approve');
    if (autoApprove === null) {
      throw missingParam('auto_approve');
    }
    const state = ctx.optionalString('state');
    const scope = await ctx.tenantScope();
    return success(
      await this.open.approveOrDeny(scope, ctx.requireLoginUser().id, {
        responseType,
        clientId,
        scope: scopeParam,
        redirectUri,
        autoApprove,
        state,
      }),
    );
  }
}
