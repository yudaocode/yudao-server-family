import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { exception } from '../../framework/common/exception/service-exception.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { ErrorCodes } from '../enums/error-code.js';
import { configResp, type ConfigRespVO, ConfigSaveReqVO } from './config.dto.js';
import { ConfigService } from './config.service.js';

/** 参数配置是 @TenantIgnore 的表，接口仍按租户鉴权（请求要带租户）。导出 Excel 在 Excel 阶段实现。 */
@Controller()
export class ConfigController {
  constructor(@Inject(ConfigService) private readonly configs: ConfigService) {}

  @Route('POST', '/infra/config/create', requirePermission('infra:config:create'))
  async createConfig(@Ctx() ctx: WebContext, @JsonBody(ConfigSaveReqVO) req: ConfigSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.configs.createConfig(ctx.client().operator, req));
  }

  @Route('PUT', '/infra/config/update', requirePermission('infra:config:update'))
  async updateConfig(@Ctx() ctx: WebContext, @JsonBody(ConfigSaveReqVO) req: ConfigSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.configs.updateConfig(ctx.client().operator, req);
    return success(true);
  }

  @Route('DELETE', '/infra/config/delete', requirePermission('infra:config:delete'))
  async deleteConfig(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.configs.deleteConfig(ctx.client().operator, id);
    return success(true);
  }

  @Route('DELETE', '/infra/config/delete-list', requirePermission('infra:config:delete'))
  async deleteConfigList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.configs.deleteConfigList(ctx.client().operator, ids.values, ids.empty);
    return success(true);
  }

  @Route('GET', '/infra/config/get', requirePermission('infra:config:query'))
  async getConfig(@Ctx() ctx: WebContext): Promise<CommonResult<ConfigRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const row = await this.configs.getConfig(id);
    return success(row === null ? null : configResp(row));
  }

  /** ConfigController#getConfigKey：不存在返回 null，不可见的配置不返回给前端。 */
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
  @Route('GET', '/infra/config/page', requirePermission('infra:config:query'))
  async getConfigPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<ConfigRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const name = query.string('name');
    const key = query.string('key');
    const type = query.int('type');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    await ctx.authorize();
    const result = await this.configs.getConfigPage({ page, name, key, type, createTime });
    return success({ list: result.list.map(configResp), total: result.total });
  }
}
