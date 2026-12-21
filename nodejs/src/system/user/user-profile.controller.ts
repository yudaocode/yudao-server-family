import { ApiBody } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { AdminUserService } from './admin-user.service.js';
import { type UserProfileRespVO, UserProfileUpdatePasswordReqVO, UserProfileUpdateReqVO } from './user.dto.js';

/** 头像上传在文件模块阶段实现。 */
@Controller()
export class UserProfileController {
  constructor(@Inject(AdminUserService) private readonly users: AdminUserService) {}

  @Route('GET', '/system/user/profile/get', AUTHENTICATED)
  async getUserProfile(@Ctx() ctx: WebContext): Promise<CommonResult<UserProfileRespVO>> {
    const ts = await ctx.tenantScope();
    return success(await this.users.getUserProfile(ts, ctx.requireLoginUser().id));
  }

  @ApiBody({ type: UserProfileUpdateReqVO })
  @Route('PUT', '/system/user/profile/update', AUTHENTICATED)
  async updateUserProfile(@Ctx() ctx: WebContext, @JsonBody(UserProfileUpdateReqVO) req: UserProfileUpdateReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.updateUserProfile(ts, ds, ctx.requireLoginUser().id, req);
    return success(true);
  }

  @ApiBody({ type: UserProfileUpdatePasswordReqVO })
  @Route('PUT', '/system/user/profile/update-password', AUTHENTICATED)
  async updateUserProfilePassword(
    @Ctx() ctx: WebContext,
    @JsonBody(UserProfileUpdatePasswordReqVO) req: UserProfileUpdatePasswordReqVO,
  ): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.updateUserProfilePassword(ts, ds, ctx.requireLoginUser().id, req);
    return success(true);
  }
}
