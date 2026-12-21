import { ApiBody } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { OAuth2UserUpdateReqVO, type OAuth2UserInfoRespVO } from './oauth2-user.dto.js';
import { OAuth2UserService, requireScope } from './oauth2-user.service.js';

@Controller()
export class OAuth2UserController {
  constructor(@Inject(OAuth2UserService) private readonly users: OAuth2UserService) {}

  /** 获得用户基本信息。Java：getUserInfo，`@PreAuthorize("@ss.hasScope('user.read')")`。 */
  @Route('GET', '/system/oauth2/user/get', AUTHENTICATED)
  async getUserInfo(@Ctx() ctx: WebContext): Promise<CommonResult<OAuth2UserInfoRespVO>> {
    requireScope(ctx.loginUser, 'user.read');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    return success(await this.users.getUserInfo(ts, ds, ctx.requireLoginUser().id));
  }

  /** 更新用户基本信息。Java：updateUserInfo，`@PreAuthorize("@ss.hasScope('user.write')")`；参数校验先于 scope 判定。 */
  @ApiBody({ type: OAuth2UserUpdateReqVO })
  @Route('PUT', '/system/oauth2/user/update', AUTHENTICATED)
  async updateUserInfo(
    @Ctx() ctx: WebContext,
    @JsonBody(OAuth2UserUpdateReqVO) req: OAuth2UserUpdateReqVO,
  ): Promise<CommonResult<boolean>> {
    requireScope(ctx.loginUser, 'user.write');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.updateUserInfo(ts, ds, ctx.requireLoginUser().id, req);
    return success(true);
  }
}
