import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { socialClientResp, type SocialClientRespVO, SocialClientSaveReqVO } from './social.dto.js';
import { SocialService } from './social.service.js';

@Controller()
export class SocialClientController {
  constructor(@Inject(SocialService) private readonly social: SocialService) {}

  @ApiBody({ type: SocialClientSaveReqVO })
  @Route('POST', '/system/social-client/create', requirePermission('system:social-client:create'))
  async createSocialClient(@Ctx() ctx: WebContext, @JsonBody(SocialClientSaveReqVO) req: SocialClientSaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.social.createSocialClient(ts, ctx.client().operator, req));
  }

  @ApiBody({ type: SocialClientSaveReqVO })
  @Route('PUT', '/system/social-client/update', requirePermission('system:social-client:update'))
  async updateSocialClient(@Ctx() ctx: WebContext, @JsonBody(SocialClientSaveReqVO) req: SocialClientSaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.social.updateSocialClient(ts, ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/social-client/delete', requirePermission('system:social-client:delete'))
  async deleteSocialClient(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.social.deleteSocialClient(ts, ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/social-client/delete-list', requirePermission('system:social-client:delete'))
  async deleteSocialClientList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.social.deleteSocialClientList(ts, ctx.client().operator, ids.values);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/social-client/get', requirePermission('system:social-client:query'))
  async getSocialClient(@Ctx() ctx: WebContext): Promise<CommonResult<SocialClientRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const found = await this.social.getSocialClient(ts, id);
    return success(found === null ? null : socialClientResp(found));
  }

  /** SocialClientPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'socialType', type: 'integer', required: false })
  @ApiQuery({ name: 'userType', type: 'integer', required: false })
  @ApiQuery({ name: 'clientId', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @Route('GET', '/system/social-client/page', requirePermission('system:social-client:query'))
  async getSocialClientPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<SocialClientRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const name = query.string('name');
    const socialType = query.int('socialType');
    const userType = query.int('userType');
    const clientId = query.string('clientId');
    const status = query.int('status');
    query.done();
    const ts = await ctx.tenantScope();
    const result = await this.social.getSocialClientPage(ts, { page, name, socialType, userType, clientId, status });
    return success({ list: result.list.map(socialClientResp), total: result.total });
  }
}
