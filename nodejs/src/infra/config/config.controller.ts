import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { exception } from '../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../framework/dict/dict-framework-utils.js';
import { sendExcel } from '../../framework/excel/excel-response.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { ErrorCodes } from '../enums/error-code.js';
import { configResp, type ConfigRespVO, ConfigSaveReqVO } from './config.dto.js';
import { exportConfigExcel } from './config.excel.js';
import type { ConfigPageQuery } from './config.repository.js';
import { ConfigService } from './config.service.js';

/** 参数配置是 @TenantIgnore 的表，接口仍按租户鉴权（请求要带租户）。 */
@Controller()
export class ConfigController {
  constructor(
    @Inject(ConfigService) private readonly configs: ConfigService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiBody({ type: ConfigSaveReqVO })
  @Route('POST', '/infra/config/create', requirePermission('infra:config:create'))
  async createConfig(@Ctx() ctx: WebContext, @JsonBody(ConfigSaveReqVO) req: ConfigSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.configs.createConfig(ctx.client().operator, req));
  }

  @ApiBody({ type: ConfigSaveReqVO })
  @Route('PUT', '/infra/config/update', requirePermission('infra:config:update'))
  async updateConfig(@Ctx() ctx: WebContext, @JsonBody(ConfigSaveReqVO) req: ConfigSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.configs.updateConfig(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/config/delete', requirePermission('infra:config:delete'))
  async deleteConfig(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.configs.deleteConfig(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/config/delete-list', requirePermission('infra:config:delete'))
  async deleteConfigList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.configs.deleteConfigList(ctx.client().operator, ids.values, ids.empty);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/config/get', requirePermission('infra:config:query'))
  async getConfig(@Ctx() ctx: WebContext): Promise<CommonResult<ConfigRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const row = await this.configs.getConfig(id);
    return success(row === null ? null : configResp(row));
  }

  /** ConfigController#getConfigKey：不存在返回 null，不可见的配置不返回给前端。 */
  @ApiQuery({ name: 'key', type: 'string' })
  @Route('GET', '/infra/config/get-value-by-key', AUTHENTICATED)
  async getConfigKey(@Ctx() ctx: WebContext): Promise<CommonResult<string | null>> {
    const key = ctx.requiredString('key');
    const row = await this.configs.getConfigByKey(key);
    if (row === null) {
      return success(null);
    }
    if (!row.visible) {
      throw exception(ErrorCodes.CONFIG_GET_VALUE_ERROR_IF_VISIBLE);
    }
    return success(row.value);
  }

  /** ConfigPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'key', type: 'string', required: false })
  @ApiQuery({ name: 'type', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/infra/config/page', requirePermission('infra:config:query'))
  async getConfigPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<ConfigRespVO>>> {
    const query = this.configPageQuery(ctx, true);
    await ctx.authorize();
    const result = await this.configs.getConfigPage(query);
    return success({ list: result.list.map(configResp), total: result.total });
  }

  /** ConfigController#exportConfig（ConfigPageReqVO 没有 @Valid，pageNo=0 照常导出；权限 infra:config:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'key', type: 'string', required: false })
  @ApiQuery({ name: 'type', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/infra/config/export-excel', requirePermission('infra:config:export'))
  async exportConfig(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.configPageQuery(ctx, false);
    await ctx.authorize();
    sendExcel(response, await exportConfigExcel(this.configs, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private configPageQuery(ctx: WebContext, validate: boolean): ConfigPageQuery {
    const query = ctx.query();
    const page = query.page(validate);
    const name = query.string('name');
    const key = query.string('key');
    const type = query.int('type');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    return { page, name, key, type, createTime };
  }
}
