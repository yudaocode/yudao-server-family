import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { invalidParam } from '../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../framework/dict/dict-framework-utils.js';
import type { ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { sendExcel } from '../../framework/excel/excel-response.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { checkMaxLength, DATE_TIME_FORMAT_THEN_SCHEMA } from '../../framework/web/binding/request-params.js';
import { AUTHENTICATED, PERMIT_ALL, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import {
  dictDataResp,
  type DictDataRespVO,
  DictDataSaveReqVO,
  dictDataSimple,
  type DictDataSimpleRespVO,
  dictTypeResp,
  type DictTypeRespVO,
  DictTypeSaveReqVO,
  dictTypeSimple,
  type DictTypeSimpleRespVO,
} from './dict.dto.js';
import { exportDictDataExcel, exportDictTypeExcel } from './dict.excel.js';
import type { DictDataPageQuery, DictTypePageQuery } from './dict.repository.js';
import { DictService } from './dict.service.js';

export interface AppDictDataRespVO {
  id: bigint;
  label: string;
  value: string;
  dictType: string;
}

/** 字典类型、字典数据是 @TenantIgnore 的表，接口仍按租户鉴权（请求要带租户）。 */
@Controller()
export class DictController {
  constructor(
    @Inject(DictService) private readonly dicts: DictService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  // ---------- 字典类型 ----------

  @ApiBody({ type: DictTypeSaveReqVO })
  @Route('POST', '/system/dict-type/create', requirePermission('system:dict:create'))
  async createDictType(@Ctx() ctx: WebContext, @JsonBody(DictTypeSaveReqVO) req: DictTypeSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.dicts.createDictType(ctx.client().operator, req));
  }

  @ApiBody({ type: DictTypeSaveReqVO })
  @Route('PUT', '/system/dict-type/update', requirePermission('system:dict:update'))
  async updateDictType(@Ctx() ctx: WebContext, @JsonBody(DictTypeSaveReqVO) req: DictTypeSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.dicts.updateDictType(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/dict-type/delete', requirePermission('system:dict:delete'))
  async deleteDictType(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.dicts.deleteDictType(id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/dict-type/delete-list', requirePermission('system:dict:delete'))
  async deleteDictTypeList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.dicts.deleteDictTypeList(ids.values, ids.empty);
    return success(true);
  }

  /** DictTypePageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'type', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/dict-type/page', requirePermission('system:dict:query'))
  async getDictTypePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<DictTypeRespVO>>> {
    const query = this.dictTypePageQuery(ctx);
    await ctx.authorize();
    const result = await this.dicts.getDictTypePage(query);
    return success({ list: result.list.map(dictTypeResp), total: result.total });
  }

  /** DictTypeController#export（@Valid DictTypePageReqVO，权限 system:dict:query）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'type', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/dict-type/export-excel', requirePermission('system:dict:query'))
  async exportDictTypeExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.dictTypePageQuery(ctx);
    await ctx.authorize();
    sendExcel(response, await exportDictTypeExcel(this.dicts, query, this.excelContext()));
  }

  private dictTypePageQuery(ctx: WebContext): DictTypePageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const name = query.string('name');
    const type = query.string('type');
    const status = query.int('status');
    const createTime = query.timeRange('createTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    query.validate(() => checkMaxLength(type, 100, '字典类型类型长度不能超过100个字符'));
    query.done();
    return { page, name, type, status, createTime };
  }

  private excelContext(): ExcelWriteContext {
    return { dicts: this.dictUtils.session(), clock: this.clock };
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/dict-type/get', requirePermission('system:dict:query'))
  async getDictType(@Ctx() ctx: WebContext): Promise<CommonResult<DictTypeRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const row = await this.dicts.getDictType(id);
    return success(row === null ? null : dictTypeResp(row));
  }

  @Route('GET', '/system/dict-type/list-all-simple', AUTHENTICATED)
  getSimpleDictTypeListAll(): Promise<CommonResult<DictTypeSimpleRespVO[]>> {
    return this.simpleTypeList();
  }

  @Route('GET', '/system/dict-type/simple-list', AUTHENTICATED)
  getSimpleDictTypeList(): Promise<CommonResult<DictTypeSimpleRespVO[]>> {
    return this.simpleTypeList();
  }

  private async simpleTypeList(): Promise<CommonResult<DictTypeSimpleRespVO[]>> {
    return success((await this.dicts.getDictTypeList()).map(dictTypeSimple));
  }

  // ---------- 字典数据 ----------

  @ApiBody({ type: DictDataSaveReqVO })
  @Route('POST', '/system/dict-data/create', requirePermission('system:dict:create'))
  async createDictData(@Ctx() ctx: WebContext, @JsonBody(DictDataSaveReqVO) req: DictDataSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.dicts.createDictData(ctx.client().operator, req));
  }

  @ApiBody({ type: DictDataSaveReqVO })
  @Route('PUT', '/system/dict-data/update', requirePermission('system:dict:update'))
  async updateDictData(@Ctx() ctx: WebContext, @JsonBody(DictDataSaveReqVO) req: DictDataSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.dicts.updateDictData(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/dict-data/delete', requirePermission('system:dict:delete'))
  async deleteDictData(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.dicts.deleteDictData(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/dict-data/delete-list', requirePermission('system:dict:delete'))
  async deleteDictDataList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.dicts.deleteDictDataList(ctx.client().operator, ids.values);
    return success(true);
  }

  @Route('GET', '/system/dict-data/list-all-simple', AUTHENTICATED)
  getSimpleDictDataListAll(): Promise<CommonResult<DictDataSimpleRespVO[]>> {
    return this.simpleDataList();
  }

  @Route('GET', '/system/dict-data/simple-list', AUTHENTICATED)
  getSimpleDictDataList(): Promise<CommonResult<DictDataSimpleRespVO[]>> {
    return this.simpleDataList();
  }

  private async simpleDataList(): Promise<CommonResult<DictDataSimpleRespVO[]>> {
    return success((await this.dicts.getDictDataList(CommonStatus.ENABLE, null)).map(dictDataSimple));
  }

  /**
   * AppDictDataController#getDictDataListByType：@PermitAll，仍校验租户；只返回启用的数据，AppDictDataRespVO 为
   * {id, label, value, dictType}。
   */
  @ApiQuery({ name: 'type', type: 'string' })
  @Route('GET', '/app-api/system/dict-data/type', PERMIT_ALL, { api: false })
  async getAppDictDataListByType(@Ctx() ctx: WebContext): Promise<CommonResult<AppDictDataRespVO[]>> {
    const type = ctx.requiredString('type');
    const list = await this.dicts.getDictDataList(CommonStatus.ENABLE, type);
    return success(list.map((row) => ({ id: row.id, label: row.label, value: row.value, dictType: row.dictType })));
  }

  /** DictDataPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'label', type: 'string', required: false })
  @ApiQuery({ name: 'dictType', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @Route('GET', '/system/dict-data/page', requirePermission('system:dict:query'))
  async getDictDataPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<DictDataRespVO>>> {
    const query = this.dictDataPageQuery(ctx);
    await ctx.authorize();
    const result = await this.dicts.getDictDataPage(query);
    return success({ list: result.list.map(dictDataResp), total: result.total });
  }

  /** DictDataController#export（@Valid DictDataPageReqVO，权限 system:dict:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'label', type: 'string', required: false })
  @ApiQuery({ name: 'dictType', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @Route('GET', '/system/dict-data/export-excel', requirePermission('system:dict:export'))
  async exportDictDataExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.dictDataPageQuery(ctx);
    await ctx.authorize();
    sendExcel(response, await exportDictDataExcel(this.dicts, query, this.excelContext()));
  }

  private dictDataPageQuery(ctx: WebContext): DictDataPageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const label = query.string('label');
    const dictType = query.string('dictType');
    const status = query.int('status');
    query.validate(() => checkMaxLength(label, 100, '字典标签长度不能超过100个字符'));
    query.validate(() => checkMaxLength(dictType, 100, '字典类型类型长度不能超过100个字符'));
    query.validate(() => {
      if (status !== null && status !== CommonStatus.ENABLE && status !== CommonStatus.DISABLE) {
        throw invalidParam('修改状态必须是 [0, 1]');
      }
    });
    query.done();
    return { page, label, dictType, status };
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/dict-data/get', requirePermission('system:dict:query'))
  async getDictData(@Ctx() ctx: WebContext): Promise<CommonResult<DictDataRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const row = await this.dicts.getDictData(id);
    return success(row === null ? null : dictDataResp(row));
  }
}
