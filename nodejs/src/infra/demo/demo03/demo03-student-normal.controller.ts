import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import type { CommonResult } from '../../../framework/common/pojo/common-result.js';
import type { PageResult } from '../../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../../framework/dict/dict-framework-utils.js';
import { JsonBody } from '../../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../../framework/web/route.js';
import { Ctx, type WebContext } from '../../../framework/web/web-context.js';
import { type Demo03StudentRespVO, Demo03StudentSaveBody } from './demo03.dto.js';
import type { Demo03Course, Demo03Grade } from './demo03.repository.js';
import { Demo03StudentMasterSubHandlers } from './demo03-student-master-sub.handlers.js';
import { Demo03StudentMasterSubService } from './demo03-student-master-sub.service.js';

@Controller()
export class Demo03StudentNormalController {
  private readonly handlers: Demo03StudentMasterSubHandlers;

  constructor(
    @Inject(Demo03StudentMasterSubService) students: Demo03StudentMasterSubService,
    @Inject(DictFrameworkUtils) dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) clock: ZoneClock,
  ) {
    this.handlers = new Demo03StudentMasterSubHandlers(students, dictUtils, clock);
  }

  @ApiBody({ type: Demo03StudentSaveBody })
  @Route('POST', '/infra/demo03-student-normal/create', requirePermission('infra:demo03-student:create'))
  createDemo03Student(@Ctx() ctx: WebContext, @JsonBody(Demo03StudentSaveBody) body: Demo03StudentSaveBody): Promise<CommonResult<bigint>> {
    return this.handlers.create(ctx, body);
  }

  @ApiBody({ type: Demo03StudentSaveBody })
  @Route('PUT', '/infra/demo03-student-normal/update', requirePermission('infra:demo03-student:update'))
  updateDemo03Student(@Ctx() ctx: WebContext, @JsonBody(Demo03StudentSaveBody) body: Demo03StudentSaveBody): Promise<CommonResult<boolean>> {
    return this.handlers.update(ctx, body);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/infra/demo03-student-normal/delete', requirePermission('infra:demo03-student:delete'))
  deleteDemo03Student(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    return this.handlers.delete(ctx);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/infra/demo03-student-normal/delete-list', requirePermission('infra:demo03-student:delete'))
  deleteDemo03StudentList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    return this.handlers.deleteList(ctx);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/infra/demo03-student-normal/get', requirePermission('infra:demo03-student:query'))
  getDemo03Student(@Ctx() ctx: WebContext): Promise<CommonResult<Demo03StudentRespVO | null>> {
    return this.handlers.get(ctx);
  }

  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'sex', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'description', type: 'string', required: false })
  @Route('GET', '/infra/demo03-student-normal/page', requirePermission('infra:demo03-student:query'))
  getDemo03StudentPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<Demo03StudentRespVO>>> {
    return this.handlers.page(ctx);
  }

  /** Java `@ApiAccessLog(operateType = EXPORT)`：访问日志的操作类型取路由表里的 EXPORT。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'sex', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'description', type: 'string', required: false })
  @Route('GET', '/infra/demo03-student-normal/export-excel', requirePermission('infra:demo03-student:export'))
  exportDemo03StudentExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    return this.handlers.exportExcel(ctx, response);
  }

  // ==================== 子表（学生课程） ====================

  @ApiQuery({ name: 'studentId', type: 'integer' })
  @Route('GET', '/infra/demo03-student-normal/demo03-course/list-by-student-id', requirePermission('infra:demo03-student:query'))
  getDemo03CourseListByStudentId(@Ctx() ctx: WebContext): Promise<CommonResult<Demo03Course[]>> {
    return this.handlers.courseListByStudentId(ctx);
  }

  // ==================== 子表（学生班级） ====================

  @ApiQuery({ name: 'studentId', type: 'integer' })
  @Route('GET', '/infra/demo03-student-normal/demo03-grade/get-by-student-id', requirePermission('infra:demo03-student:query'))
  getDemo03GradeByStudentId(@Ctx() ctx: WebContext): Promise<CommonResult<Demo03Grade | null>> {
    return this.handlers.gradeByStudentId(ctx);
  }
}
