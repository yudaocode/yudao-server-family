import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { ApiFile } from '../../framework/web/openapi-response.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { attachmentHeaders, responseContentType } from '../file/file.controller.js';
import {
  codegenColumnResp,
  CodegenCreateListReqVO,
  type CodegenDetailRespVO,
  codegenPreviewResp,
  type CodegenPreviewRespVO,
  codegenTableResp,
  type CodegenTableRespVO,
  CodegenUpdateBody,
  databaseTableResp,
  type DatabaseTableRespVO,
  parseCodegenUpdate,
} from './codegen.dto.js';
import { CodegenService } from './codegen.service.js';
import { zip } from './engine/zip.js';

@Controller()
export class CodegenController {
  constructor(
    @Inject(CodegenService) private readonly codegen: CodegenService,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiQuery({ name: 'dataSourceConfigId', type: 'integer' })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'comment', type: 'string', required: false })
  @Route('GET', '/infra/codegen/db/table/list', requirePermission('infra:codegen:query'))
  async getDatabaseTableList(@Ctx() ctx: WebContext): Promise<CommonResult<DatabaseTableRespVO[]>> {
    const dataSourceConfigId = ctx.requiredLong('dataSourceConfigId');
    await ctx.authorize();
    const tables = await this.codegen.getDatabaseTableList(dataSourceConfigId, ctx.optionalString('name'), ctx.optionalString('comment'));
    return success(tables.map(databaseTableResp));
  }

  @ApiQuery({ name: 'dataSourceConfigId', type: 'integer' })
  @Route('GET', '/infra/codegen/table/list', requirePermission('infra:codegen:query'))
  async getCodegenTableList(@Ctx() ctx: WebContext): Promise<CommonResult<CodegenTableRespVO[]>> {
    const dataSourceConfigId = ctx.requiredLong('dataSourceConfigId');
    await ctx.authorize();
    return success((await this.codegen.getCodegenTableList(dataSourceConfigId)).map(codegenTableResp));
  }

  /** CodegenTablePageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'tableName', type: 'string', required: false })
  @ApiQuery({ name: 'tableComment', type: 'string', required: false })
  @ApiQuery({ name: 'className', type: 'string', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/infra/codegen/table/page', requirePermission('infra:codegen:query'))
  async getCodegenTablePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<CodegenTableRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const tableName = query.string('tableName');
    const tableComment = query.string('tableComment');
    const className = query.string('className');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    await ctx.authorize();
    const result = await this.codegen.getCodegenTablePage({ page, tableName, tableComment, className, createTime });
    return success({ list: result.list.map(codegenTableResp), total: result.total });
  }

  /** CodegenController#getCodegenDetail：表不存在时 table 为 null、columns 为空数组。 */
  @ApiQuery({ name: 'tableId', type: 'integer' })
  @Route('GET', '/infra/codegen/detail', requirePermission('infra:codegen:query'))
  async getCodegenDetail(@Ctx() ctx: WebContext): Promise<CommonResult<CodegenDetailRespVO>> {
    const tableId = ctx.requiredLong('tableId');
    await ctx.authorize();
    const table = await this.codegen.getCodegenTable(tableId);
    const columns = await this.codegen.getCodegenColumnList(tableId);
    return success({ table: table === null ? null : codegenTableResp(table), columns: columns.map(codegenColumnResp) });
  }

  /** CodegenController#createCodegenList：作者取登录用户的昵称（SecurityFrameworkUtils#getLoginUserNickname），没有时为 null。 */
  @ApiBody({ type: CodegenCreateListReqVO })
  @Route('POST', '/infra/codegen/create-list', requirePermission('infra:codegen:create'))
  async createCodegenList(
    @Ctx() ctx: WebContext,
    @JsonBody(CodegenCreateListReqVO) req: CodegenCreateListReqVO,
  ): Promise<CommonResult<bigint[]>> {
    await ctx.authorize();
    const author = ctx.loginUser?.info.nickname ?? null;
    return success(await this.codegen.createCodegenList(ctx.client().operator, author, req));
  }

  @ApiBody({ type: CodegenUpdateBody })
  @Route('PUT', '/infra/codegen/update', requirePermission('infra:codegen:update'))
  async updateCodegen(@Ctx() ctx: WebContext, @JsonBody(CodegenUpdateBody) body: CodegenUpdateBody): Promise<CommonResult<boolean>> {
    const req = parseCodegenUpdate(body);
    await ctx.authorize();
    await this.codegen.updateCodegen(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'tableId', type: 'integer' })
  @Route('PUT', '/infra/codegen/sync-from-db', requirePermission('infra:codegen:update'))
  async syncCodegenFromDB(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const tableId = ctx.requiredLong('tableId');
    await ctx.authorize();
    await this.codegen.syncCodegenFromDB(ctx.client().operator, tableId);
    return success(true);
  }

  @ApiQuery({ name: 'tableId', type: 'integer' })
  @Route('DELETE', '/infra/codegen/delete', requirePermission('infra:codegen:delete'))
  async deleteCodegen(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const tableId = ctx.requiredLong('tableId');
    await ctx.authorize();
    await this.codegen.deleteCodegen(ctx.client().operator, tableId);
    return success(true);
  }

  @ApiQuery({ name: 'tableIds', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/codegen/delete-list', requirePermission('infra:codegen:delete'))
  async deleteCodegenList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const tableIds = ctx.requiredLongList('tableIds');
    await ctx.authorize();
    await this.codegen.deleteCodegenList(ctx.client().operator, tableIds);
    return success(true);
  }

  @ApiQuery({ name: 'tableId', type: 'integer' })
  @Route('GET', '/infra/codegen/preview', requirePermission('infra:codegen:preview'))
  async previewCodegen(@Ctx() ctx: WebContext): Promise<CommonResult<CodegenPreviewRespVO[]>> {
    const tableId = ctx.requiredLong('tableId');
    await ctx.authorize();
    return success((await this.codegen.generationCodes(tableId)).map(codegenPreviewResp));
  }

  /**
   * CodegenController#downloadCodegen：hutool ZipUtil.zip 按生成顺序写入各文件（DEFLATED，不写目录项），经
   * FileTypeUtils#writeAttachment 以附件输出 codegen.zip。
   */
  @ApiFile('application/zip')
  @ApiQuery({ name: 'tableId', type: 'integer' })
  @Route('GET', '/infra/codegen/download', requirePermission('infra:codegen:download'))
  async downloadCodegen(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const tableId = ctx.requiredLong('tableId');
    await ctx.authorize();
    const files = await this.codegen.generationCodes(tableId);
    const content = zip(
      files.map((file) => ({ path: file.path, content: Buffer.from(file.code, 'utf8') })),
      this.clock.format(new Date()),
    );
    // 用 setHeader 原样写出：Express 的 res.set 会给 text 类型的 Content-Type 补上 charset
    response.status(200);
    for (const [name, value] of Object.entries(attachmentHeaders('codegen.zip', content))) {
      response.setHeader(name, name === 'Content-Type' ? responseContentType(value) : value);
    }
    response.end(content);
  }
}
