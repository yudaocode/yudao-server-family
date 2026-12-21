import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import { JsonBody } from '../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { dataSourceConfigResp, type DataSourceConfigRespVO, DataSourceConfigSaveReqVO } from './data-source-config.dto.js';
import { DataSourceConfigService } from './data-source-config.service.js';

@Controller()
export class DataSourceConfigController {
  constructor(@Inject(DataSourceConfigService) private readonly configs: DataSourceConfigService) {}

  @ApiBody({ type: DataSourceConfigSaveReqVO })
  @Route('POST', '/infra/data-source-config/create', requirePermission('infra:data-source-config:create'))
  async createDataSourceConfig(
    @Ctx() ctx: WebContext,
    @JsonBody(DataSourceConfigSaveReqVO) body: DataSourceConfigSaveReqVO,
  ): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.configs.createDataSourceConfig(ctx.client().operator, body));
  }

  @ApiBody({ type: DataSourceConfigSaveReqVO })
  @Route('PUT', '/infra/data-source-config/update', requirePermission('infra:data-source-config:update'))
  async updateDataSourceConfig(
    @Ctx() ctx: WebContext,
    @JsonBody(DataSourceConfigSaveReqVO) body: DataSourceConfigSaveReqVO,
  ): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.configs.updateDataSourceConfig(ctx.client().operator, body);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/data-source-config/delete', requirePermission('infra:data-source-config:delete'))
  async deleteDataSourceConfig(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.configs.deleteDataSourceConfig(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/data-source-config/delete-list', requirePermission('infra:data-source-config:delete'))
  async deleteDataSourceConfigList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.configs.deleteDataSourceConfigList(ctx.client().operator, ids.values);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/data-source-config/get', requirePermission('infra:data-source-config:query'))
  async getDataSourceConfig(@Ctx() ctx: WebContext): Promise<CommonResult<DataSourceConfigRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const config = await this.configs.getDataSourceConfig(id);
    return success(config === null ? null : dataSourceConfigResp(config));
  }

  @Route('GET', '/infra/data-source-config/list', requirePermission('infra:data-source-config:query'))
  async getDataSourceConfigList(@Ctx() ctx: WebContext): Promise<CommonResult<DataSourceConfigRespVO[]>> {
    await ctx.authorize();
    return success((await this.configs.getDataSourceConfigList()).map(dataSourceConfigResp));
  }
}
