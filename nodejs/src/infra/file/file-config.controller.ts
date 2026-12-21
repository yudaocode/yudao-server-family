import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { type BoundWithMap, JsonBodyWithJavaMap } from '../../framework/web/binding/map-body.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { fileConfigResp, type FileConfigRespVO, FileConfigSaveReqVO } from './file.dto.js';
import { FileConfigService } from './file-config.service.js';

@Controller()
export class FileConfigController {
  constructor(@Inject(FileConfigService) private readonly configs: FileConfigService) {}

  @ApiBody({ type: FileConfigSaveReqVO })
  @Route('POST', '/infra/file-config/create', requirePermission('infra:file-config:create'))
  async createFileConfig(
    @Ctx() ctx: WebContext,
    @JsonBodyWithJavaMap({ dto: FileConfigSaveReqVO, member: 'config' }) body: BoundWithMap<FileConfigSaveReqVO>,
  ): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.configs.createFileConfig(ctx.client().operator, body.dto, body.map));
  }

  @ApiBody({ type: FileConfigSaveReqVO })
  @Route('PUT', '/infra/file-config/update', requirePermission('infra:file-config:update'))
  async updateFileConfig(
    @Ctx() ctx: WebContext,
    @JsonBodyWithJavaMap({ dto: FileConfigSaveReqVO, member: 'config' }) body: BoundWithMap<FileConfigSaveReqVO>,
  ): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.configs.updateFileConfig(ctx.client().operator, body.dto, body.map);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('PUT', '/infra/file-config/update-master', requirePermission('infra:file-config:update'))
  async updateFileConfigMaster(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.configs.updateFileConfigMaster(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/file-config/delete', requirePermission('infra:file-config:delete'))
  async deleteFileConfig(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.configs.deleteFileConfig(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/file-config/delete-list', requirePermission('infra:file-config:delete'))
  async deleteFileConfigList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.configs.deleteFileConfigList(ctx.client().operator, ids.values, ids.empty);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/file-config/get', requirePermission('infra:file-config:query'))
  async getFileConfig(@Ctx() ctx: WebContext): Promise<CommonResult<FileConfigRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const found = await this.configs.getFileConfig(id);
    return success(found === null ? null : fileConfigResp(found));
  }

  /** FileConfigPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'storage', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/infra/file-config/page', requirePermission('infra:file-config:query'))
  async getFileConfigPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<FileConfigRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const name = query.string('name');
    const storage = query.int('storage');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    await ctx.authorize();
    const result = await this.configs.getFileConfigPage({ page, name, storage, createTime });
    return success({ list: result.list.map(fileConfigResp), total: result.total });
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/file-config/test', requirePermission('infra:file-config:query'))
  async testFileConfig(@Ctx() ctx: WebContext): Promise<CommonResult<string>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    return success(await this.configs.testFileConfig(ctx.client().operator, id));
  }
}
