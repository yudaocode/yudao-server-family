import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { type LoginUser } from '../../framework/security/login-user.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { SocialUserBindReqVO, socialUserBrief, socialUserResp, type SocialUserRespVO, SocialUserUnbindReqVO } from './social.dto.js';
import { BindPurpose, SocialService } from './social.service.js';

/**
 * 本人的绑定、解绑与绑定列表按登录用户自己的租户读写，不随 visit-tenant-id 切换（Java 这三个接口不在 ignore-visit-urls
 * 里，访问其它租户时会在目标租户写入或清理本人编号的绑定）。
 */
async function ownTenant(ctx: WebContext): Promise<{ ts: TenantScope; user: LoginUser }> {
  const ts = await ctx.tenantScope();
  const user = ctx.requireLoginUser();
  return { ts: ts.ignored ? ts : TenantScope.of(user.tenantId), user };
}

/** 小程序订阅消息测试接口 `send-subscribe-message` 在 `social-client-subscribe.controller.ts`。 */
@Controller()
export class SocialUserController {
  constructor(@Inject(SocialService) private readonly social: SocialService) {}

  @ApiBody({ type: SocialUserBindReqVO })
  @Route('POST', '/system/social-user/bind', AUTHENTICATED)
  async socialBind(@Ctx() ctx: WebContext, @JsonBody(SocialUserBindReqVO) req: SocialUserBindReqVO): Promise<CommonResult<boolean>> {
    const { ts, user } = await ownTenant(ctx);
    // 字段校验已保证 type、code、state 非空
    await this.social.bindSocialUser(
      ts,
      user.id,
      UserType.ADMIN,
      req.type ?? 0,
      req.code ?? '',
      req.state ?? '',
      ctx.client().operator,
      BindPurpose.FOR_PROFILE,
    );
    return success(true);
  }

  @ApiBody({ type: SocialUserUnbindReqVO })
  @Route('DELETE', '/system/social-user/unbind', AUTHENTICATED)
  async socialUnbind(@Ctx() ctx: WebContext, @JsonBody(SocialUserUnbindReqVO) req: SocialUserUnbindReqVO): Promise<CommonResult<boolean>> {
    const { ts, user } = await ownTenant(ctx);
    await this.social.unbindSocialUser(ts, user.id, UserType.ADMIN, req.type, req.openid);
    return success(true);
  }

  @Route('GET', '/system/social-user/get-bind-list', AUTHENTICATED)
  async getSocialUserList(@Ctx() ctx: WebContext): Promise<CommonResult<SocialUserRespVO[]>> {
    const { ts, user } = await ownTenant(ctx);
    const rows = await this.social.getSocialUserList(ts, user.id, UserType.ADMIN);
    return success(rows.map(socialUserBrief));
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/social-user/get', requirePermission('system:social-user:query'))
  async getSocialUser(@Ctx() ctx: WebContext): Promise<CommonResult<SocialUserRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const found = await this.social.getSocialUser(ts, id);
    return success(found === null ? null : socialUserResp(found));
  }

  /** SocialUserPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'type', type: 'integer', required: false })
  @ApiQuery({ name: 'nickname', type: 'string', required: false })
  @ApiQuery({ name: 'openid', type: 'string', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/social-user/page', requirePermission('system:social-user:query'))
  async getSocialUserPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<SocialUserRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const type = query.int('type');
    const nickname = query.string('nickname');
    const openid = query.string('openid');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    const ts = await ctx.tenantScope();
    const result = await this.social.getSocialUserPage(ts, { page, type, nickname, openid, createTime });
    return success({ list: result.list.map(socialUserResp), total: result.total });
  }
}
