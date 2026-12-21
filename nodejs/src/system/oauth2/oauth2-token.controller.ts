import { ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { AuthService } from '../auth/auth.service.js';
import { LoginLogType } from '../enums/index.js';
import { OAuth2TokenService } from './oauth2-token.service.js';
import type { OAuth2AccessTokenRespVO } from './oauth2.dto.js';

@Controller()
export class OAuth2TokenController {
  constructor(
    @Inject(OAuth2TokenService) private readonly tokens: OAuth2TokenService,
    @Inject(AuthService) private readonly auth: AuthService,
  ) {}

  /** OAuth2AccessTokenPageReqVO（@Valid），只返回请求租户内有效期内的令牌。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userId', type: 'integer', required: false })
  @ApiQuery({ name: 'userType', type: 'integer', required: false })
  @ApiQuery({ name: 'clientId', type: 'string', required: false })
  @Route('GET', '/system/oauth2-token/page', requirePermission('system:oauth2-token:page'))
  async getAccessTokenPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<OAuth2AccessTokenRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const userId = query.long('userId');
    const userType = query.int('userType');
    const clientId = query.string('clientId');
    query.done();
    await ctx.authorize();
    const scope = await ctx.tenantScope();
    return success(await this.tokens.getAccessTokenPage(scope, { page, userId, userType, clientId }));
  }

  /** 经 AdminAuthService#logout 删除，登录日志类型 LOGOUT_DELETE；令牌不存在照常成功。 */
  @ApiQuery({ name: 'accessToken', type: 'string' })
  @Route('DELETE', '/system/oauth2-token/delete', requirePermission('system:oauth2-token:delete'))
  async deleteAccessToken(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const accessToken = ctx.requiredString('accessToken');
    await ctx.authorize();
    await this.logout(ctx, [accessToken]);
    return success(true);
  }

  @ApiQuery({ name: 'accessTokens', type: 'string', isArray: true })
  @Route('DELETE', '/system/oauth2-token/delete-list', requirePermission('system:oauth2-token:delete'))
  async deleteAccessTokenList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const accessTokens = ctx.requiredStringList('accessTokens');
    await ctx.authorize();
    await this.logout(ctx, accessTokens);
    return success(true);
  }

  /** 逐个登出，前面的删除不因后面的失败回滚（同 Java，没有事务）。 */
  private async logout(ctx: WebContext, accessTokens: readonly string[]): Promise<void> {
    const scope = await ctx.tenantScope();
    for (const accessToken of accessTokens) {
      await this.auth.logout(scope, ctx.client(), accessToken, LoginLogType.LOGOUT_DELETE);
    }
  }
}
