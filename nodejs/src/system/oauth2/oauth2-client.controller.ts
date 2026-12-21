import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { OAuth2ClientService } from './oauth2-client.service.js';
import { oauth2ClientResp, type OAuth2ClientRespVO, OAuth2ClientSaveReqVO } from './oauth2.dto.js';

@Controller()
export class OAuth2ClientController {
  constructor(@Inject(OAuth2ClientService) private readonly clients: OAuth2ClientService) {}

  @ApiBody({ type: OAuth2ClientSaveReqVO })
  @Route('POST', '/system/oauth2-client/create', requirePermission('system:oauth2-client:create'))
  async createOAuth2Client(
    @Ctx() ctx: WebContext,
    @JsonBody(OAuth2ClientSaveReqVO) body: OAuth2ClientSaveReqVO,
  ): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.clients.createOAuth2Client(ctx.client().operator, body));
  }

  @ApiBody({ type: OAuth2ClientSaveReqVO })
  @Route('PUT', '/system/oauth2-client/update', requirePermission('system:oauth2-client:update'))
  async updateOAuth2Client(
    @Ctx() ctx: WebContext,
    @JsonBody(OAuth2ClientSaveReqVO) body: OAuth2ClientSaveReqVO,
  ): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.clients.updateOAuth2Client(ctx.client().operator, body);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/oauth2-client/delete', requirePermission('system:oauth2-client:delete'))
  async deleteOAuth2Client(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.clients.deleteOAuth2Client(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/oauth2-client/delete-list', requirePermission('system:oauth2-client:delete'))
  async deleteOAuth2ClientList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.clients.deleteOAuth2ClientList(ctx.client().operator, ids.values);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/oauth2-client/get', requirePermission('system:oauth2-client:query'))
  async getOAuth2Client(@Ctx() ctx: WebContext): Promise<CommonResult<OAuth2ClientRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const found = await this.clients.getOAuth2Client(id);
    return success(found === null ? null : oauth2ClientResp(found));
  }

  /** OAuth2ClientPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @Route('GET', '/system/oauth2-client/page', requirePermission('system:oauth2-client:query'))
  async getOAuth2ClientPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<OAuth2ClientRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const name = query.string('name');
    const status = query.int('status');
    query.done();
    await ctx.authorize();
    const result = await this.clients.getOAuth2ClientPage({ page, name, status });
    return success({ list: result.list.map(oauth2ClientResp), total: result.total });
  }
}
