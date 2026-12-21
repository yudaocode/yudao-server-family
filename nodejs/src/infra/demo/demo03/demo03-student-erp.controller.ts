import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import { type CommonResult, success } from '../../../framework/common/pojo/common-result.js';
import type { PageParam } from '../../../framework/common/pojo/page-param.js';
import type { PageResult } from '../../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../../framework/dict/dict-framework-utils.js';
import { JsonBody } from '../../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../../framework/web/route.js';
import { Ctx, type WebContext } from '../../../framework/web/web-context.js';
import { writeExcelDownload } from '../demo.common.js';
import { bindDemo03StudentPageQuery } from './demo03.controller-support.js';
import {
  Demo03CourseDO,
  demo03CourseResp,
  Demo03GradeDO,
  demo03GradeResp,
  demo03StudentResp,
  Demo03StudentErpSaveReqVO,
  type Demo03StudentRespVO,
} from './demo03.dto.js';
import { exportDemo03StudentExcel } from './demo03.excel.js';
import type { Demo03Course, Demo03Grade } from './demo03.repository.js';
import { Demo03StudentErpService } from './demo03-student-erp.service.js';

/** 子表分页（`PageParam pageReqVO` 没有 @Valid，页码、条数不校验）加必填的 studentId。 */
function bindSubPage(ctx: WebContext): { page: PageParam; studentId: bigint } {
  const query = ctx.query();
  const page = query.page(false);
  query.done();
  return { page, studentId: ctx.requiredLong('studentId') };
}

@Controller()
export class Demo03StudentErpController {
  constructor(
    @Inject(Demo03StudentErpService) private readonly students: Demo03StudentErpService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiBody({ type: Demo03StudentErpSaveReqVO })
  @Route('POST', '/infra/demo03-student-erp/create', requirePermission('infra:demo03-student:create'))
  async createDemo03Student(@Ctx() ctx: WebContext, @JsonBody(Demo03StudentErpSaveReqVO) req: Demo03StudentErpSaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.students.createDemo03Student(ts, ctx.client().operator, req));
  }

  @ApiBody({ type: Demo03StudentErpSaveReqVO })
  @Route('PUT', '/infra/demo03-student-erp/update', requirePermission('infra:demo03-student:update'))
  async updateDemo03Student(@Ctx() ctx: WebContext, @JsonBody(Demo03StudentErpSaveReqVO) req: Demo03StudentErpSaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.students.updateDemo03Student(ts, ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/demo03-student-erp/delete', requirePermission('infra:demo03-student:delete'))
  async deleteDemo03Student(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.students.deleteDemo03Student(ts, ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/demo03-student-erp/delete-list', requirePermission('infra:demo03-student:delete'))
  async deleteDemo03StudentList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.students.deleteDemo03StudentList(ts, ctx.client().operator, ids);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/demo03-student-erp/get', requirePermission('infra:demo03-student:query'))
  async getDemo03Student(@Ctx() ctx: WebContext): Promise<CommonResult<Demo03StudentRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const row = await this.students.getDemo03Student(ts, id);
    return success(row === null ? null : demo03StudentResp(row));
  }

  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'sex', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'description', type: 'string', required: false })
  @Route('GET', '/infra/demo03-student-erp/page', requirePermission('infra:demo03-student:query'))
  async getDemo03StudentPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<Demo03StudentRespVO>>> {
    const req = bindDemo03StudentPageQuery(ctx);
    const ts = await ctx.tenantScope();
    const result = await this.students.getDemo03StudentPage(ts, req);
    return success({ list: result.list.map(demo03StudentResp), total: result.total });
  }

  /** Java `@ApiAccessLog(operateType = EXPORT)`：访问日志的操作类型取路由表里的 EXPORT。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'sex', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'description', type: 'string', required: false })
  @Route('GET', '/infra/demo03-student-erp/export-excel', requirePermission('infra:demo03-student:export'))
  async exportDemo03StudentExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const req = bindDemo03StudentPageQuery(ctx);
    const ts = await ctx.tenantScope();
    const download = await exportDemo03StudentExcel(this.students, ts, req, { dicts: this.dictUtils.session(), clock: this.clock });
    writeExcelDownload(response, download);
  }

  // ==================== 子表（学生课程） ====================

  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'studentId', type: 'integer' })
  @Route('GET', '/infra/demo03-student-erp/demo03-course/page', requirePermission('infra:demo03-student:query'))
  async getDemo03CoursePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<Demo03Course>>> {
    const { page, studentId } = bindSubPage(ctx);
    const ts = await ctx.tenantScope();
    const result = await this.students.getDemo03CoursePage(ts, page, studentId);
    return success({ list: result.list.map(demo03CourseResp), total: result.total });
  }

  @ApiBody({ type: Demo03CourseDO })
  @Route('POST', '/infra/demo03-student-erp/demo03-course/create', requirePermission('infra:demo03-student:create'))
  async createDemo03Course(@Ctx() ctx: WebContext, @JsonBody(Demo03CourseDO) course: Demo03CourseDO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.students.createDemo03Course(ts, ctx.client().operator, course));
  }

  @ApiBody({ type: Demo03CourseDO })
  @Route('PUT', '/infra/demo03-student-erp/demo03-course/update', requirePermission('infra:demo03-student:update'))
  async updateDemo03Course(@Ctx() ctx: WebContext, @JsonBody(Demo03CourseDO) course: Demo03CourseDO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.students.updateDemo03Course(ts, ctx.client().operator, course);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/demo03-student-erp/demo03-course/delete', requirePermission('infra:demo03-student:delete'))
  async deleteDemo03Course(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.students.deleteDemo03Course(ts, ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/demo03-student-erp/demo03-course/delete-list', requirePermission('infra:demo03-student:delete'))
  async deleteDemo03CourseList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.students.deleteDemo03CourseList(ts, ctx.client().operator, ids);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/demo03-student-erp/demo03-course/get', requirePermission('infra:demo03-student:query'))
  async getDemo03Course(@Ctx() ctx: WebContext): Promise<CommonResult<Demo03Course | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const row = await this.students.getDemo03Course(ts, id);
    return success(row === null ? null : demo03CourseResp(row));
  }

  // ==================== 子表（学生班级） ====================

  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'studentId', type: 'integer' })
  @Route('GET', '/infra/demo03-student-erp/demo03-grade/page', requirePermission('infra:demo03-student:query'))
  async getDemo03GradePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<Demo03Grade>>> {
    const { page, studentId } = bindSubPage(ctx);
    const ts = await ctx.tenantScope();
    const result = await this.students.getDemo03GradePage(ts, page, studentId);
    return success({ list: result.list.map(demo03GradeResp), total: result.total });
  }

  @ApiBody({ type: Demo03GradeDO })
  @Route('POST', '/infra/demo03-student-erp/demo03-grade/create', requirePermission('infra:demo03-student:create'))
  async createDemo03Grade(@Ctx() ctx: WebContext, @JsonBody(Demo03GradeDO) grade: Demo03GradeDO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.students.createDemo03Grade(ts, ctx.client().operator, grade));
  }

  @ApiBody({ type: Demo03GradeDO })
  @Route('PUT', '/infra/demo03-student-erp/demo03-grade/update', requirePermission('infra:demo03-student:update'))
  async updateDemo03Grade(@Ctx() ctx: WebContext, @JsonBody(Demo03GradeDO) grade: Demo03GradeDO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.students.updateDemo03Grade(ts, ctx.client().operator, grade);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/demo03-student-erp/demo03-grade/delete', requirePermission('infra:demo03-student:delete'))
  async deleteDemo03Grade(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.students.deleteDemo03Grade(ts, ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/demo03-student-erp/demo03-grade/delete-list', requirePermission('infra:demo03-student:delete'))
  async deleteDemo03GradeList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.students.deleteDemo03GradeList(ts, ctx.client().operator, ids);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/demo03-student-erp/demo03-grade/get', requirePermission('infra:demo03-student:query'))
  async getDemo03Grade(@Ctx() ctx: WebContext): Promise<CommonResult<Demo03Grade | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const row = await this.students.getDemo03Grade(ts, id);
    return success(row === null ? null : demo03GradeResp(row));
  }
}
