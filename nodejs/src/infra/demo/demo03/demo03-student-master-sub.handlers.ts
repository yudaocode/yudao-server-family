import type { Response } from 'express';

import { type CommonResult, success } from '../../../framework/common/pojo/common-result.js';
import type { PageResult } from '../../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../../framework/db/zone-clock.js';
import type { DictFrameworkUtils } from '../../../framework/dict/dict-framework-utils.js';
import type { WebContext } from '../../../framework/web/web-context.js';
import { writeExcelDownload } from '../demo.common.js';
import { bindDemo03StudentPageQuery } from './demo03.controller-support.js';
import {
  type Demo03StudentRespVO,
  demo03CourseResp,
  demo03GradeResp,
  demo03StudentResp,
  type Demo03StudentSaveBody,
  parseDemo03StudentSave,
} from './demo03.dto.js';
import { exportDemo03StudentExcel } from './demo03.excel.js';
import type { Demo03Course, Demo03Grade } from './demo03.repository.js';
import type { Demo03StudentMasterSubService } from './demo03-student-master-sub.service.js';

/**
 * normal 与 inner 两个控制器共用的处理逻辑（Java 基线里两个 Controller 的方法逐个相同，只有路径前缀不同）。
 * 路由与权限码由各控制器登记，参数绑定先于权限判定（ctx.tenantScope() 先行判定）。
 */
export class Demo03StudentMasterSubHandlers {
  constructor(
    private readonly students: Demo03StudentMasterSubService,
    private readonly dictUtils: DictFrameworkUtils,
    private readonly clock: ZoneClock,
  ) {}

  async create(ctx: WebContext, body: Demo03StudentSaveBody): Promise<CommonResult<bigint>> {
    const req = parseDemo03StudentSave(body);
    const ts = await ctx.tenantScope();
    return success(await this.students.createDemo03Student(ts, ctx.client().operator, req));
  }

  async update(ctx: WebContext, body: Demo03StudentSaveBody): Promise<CommonResult<boolean>> {
    const req = parseDemo03StudentSave(body);
    const ts = await ctx.tenantScope();
    await this.students.updateDemo03Student(ts, ctx.client().operator, req);
    return success(true);
  }

  async delete(ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.students.deleteDemo03Student(ts, ctx.client().operator, id);
    return success(true);
  }

  async deleteList(ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.students.deleteDemo03StudentList(ts, ctx.client().operator, ids);
    return success(true);
  }

  async get(ctx: WebContext): Promise<CommonResult<Demo03StudentRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const row = await this.students.getDemo03Student(ts, id);
    return success(row === null ? null : demo03StudentResp(row));
  }

  async page(ctx: WebContext): Promise<CommonResult<PageResult<Demo03StudentRespVO>>> {
    const req = bindDemo03StudentPageQuery(ctx);
    const ts = await ctx.tenantScope();
    const result = await this.students.getDemo03StudentPage(ts, req);
    return success({ list: result.list.map(demo03StudentResp), total: result.total });
  }

  async exportExcel(ctx: WebContext, response: Response): Promise<void> {
    const req = bindDemo03StudentPageQuery(ctx);
    const ts = await ctx.tenantScope();
    const download = await exportDemo03StudentExcel(this.students, ts, req, { dicts: this.dictUtils.session(), clock: this.clock });
    writeExcelDownload(response, download);
  }

  async courseListByStudentId(ctx: WebContext): Promise<CommonResult<Demo03Course[]>> {
    const studentId = ctx.requiredLong('studentId');
    const ts = await ctx.tenantScope();
    return success((await this.students.getDemo03CourseListByStudentId(ts, studentId)).map(demo03CourseResp));
  }

  async gradeByStudentId(ctx: WebContext): Promise<CommonResult<Demo03Grade | null>> {
    const studentId = ctx.requiredLong('studentId');
    const ts = await ctx.tenantScope();
    const row = await this.students.getDemo03GradeByStudentId(ts, studentId);
    return success(row === null ? null : demo03GradeResp(row));
  }
}
