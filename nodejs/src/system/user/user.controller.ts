import { ApiBody, ApiConsumes, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Req, Res } from '@nestjs/common';
import type { Request, Response } from 'express';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { javaTrim } from '../../framework/common/util/string/string.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../framework/dict/dict-framework-utils.js';
import type { ExcelWriteContext } from '../../framework/excel/excel-column.js';
import { sendExcel } from '../../framework/excel/excel-response.js';
import { fileAsBooleanError, formFile } from '../../framework/web/binding/multipart.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { sendSuccessJson } from '../../framework/web/json/json-response.js';
import { ApiFile } from '../../framework/web/openapi-response.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { DictService } from '../dict/dict.service.js';
import { DictTypes } from '../enums/index.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { AdminUserService } from './admin-user.service.js';
import { UserImportService } from './user-import.service.js';
import { exportUserExcel, exportUserImportTemplate, readUserImportExcel } from './user.excel.js';
import {
  userResp,
  type UserRespVO,
  UserSaveReqVO,
  userSimple,
  type UserSimpleRespVO,
  UserUpdatePasswordReqVO,
  UserUpdateStatusReqVO,
} from './user.dto.js';

/** UserPageReqVO（含 deptId、roleId，数据权限范围由 service 补充）。 */
type UserPageQuery = Parameters<AdminUserService['getUserPage']>[2];

@Controller()
export class UserController {
  constructor(
    @Inject(AdminUserService) private readonly users: AdminUserService,
    @Inject(DictService) private readonly dicts: DictService,
    @Inject(UserImportService) private readonly userImports: UserImportService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiBody({ type: UserSaveReqVO })
  @Route('POST', '/system/user/create', requirePermission('system:user:create'))
  async createUser(@Ctx() ctx: WebContext, @JsonBody(UserSaveReqVO) req: UserSaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    return success(await this.users.createUserWithLog(ctx.operateRequest(), ts, ds, req));
  }

  @ApiBody({ type: UserSaveReqVO })
  @Route('PUT', '/system/user/update', requirePermission('system:user:update'))
  async updateUser(@Ctx() ctx: WebContext, @JsonBody(UserSaveReqVO) req: UserSaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.updateUser(ctx.operateRequest(), ts, ds, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/user/delete', requirePermission('system:user:delete'))
  async deleteUser(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.deleteUser(ctx.operateRequest(), ts, ds, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/user/delete-list', requirePermission('system:user:delete'))
  async deleteUserList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.deleteUserList(ctx.client().operator, ts, ds, ids);
    return success(true);
  }

  @ApiBody({ type: UserUpdatePasswordReqVO })
  @Route('PUT', '/system/user/update-password', requirePermission('system:user:update-password'))
  async updateUserPassword(@Ctx() ctx: WebContext, @JsonBody(UserUpdatePasswordReqVO) req: UserUpdatePasswordReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.updateUserPassword(ctx.operateRequest(), ts, ds, req.id as bigint, req.password as string);
    return success(true);
  }

  @ApiBody({ type: UserUpdateStatusReqVO })
  @Route('PUT', '/system/user/update-status', requirePermission('system:user:update'))
  async updateUserStatus(@Ctx() ctx: WebContext, @JsonBody(UserUpdateStatusReqVO) req: UserUpdateStatusReqVO): Promise<CommonResult<boolean>> {
    // @InDict(type = common_status) 在 Bean Validation 阶段查字典，先于鉴权
    await this.dicts.validateInDict(DictTypes.COMMON_STATUS, req.status);
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.updateUserStatus(ctx.client().operator, ts, ds, req.id as bigint, req.status as number);
    return success(true);
  }

  /** UserPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'username', type: 'string', required: false })
  @ApiQuery({ name: 'mobile', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'deptId', type: 'integer', required: false })
  @ApiQuery({ name: 'roleId', type: 'integer', required: false })
  @Route('GET', '/system/user/page', requirePermission('system:user:query'))
  async getUserPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<UserRespVO>>> {
    const query = this.userPageQuery(ctx);
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    const result = await this.users.getUserPage(ts, ds, query);
    if (result.list.length === 0) {
      return success({ list: [], total: result.total });
    }
    const depts = await this.users.deptMap(ts, ds, result.list);
    return success({ list: result.list.map((user) => userResp(user, depts)), total: result.total });
  }

  private userPageQuery(ctx: WebContext): UserPageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const username = query.string('username');
    const mobile = query.string('mobile');
    const status = query.int('status');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    const deptId = query.long('deptId');
    const roleId = query.long('roleId');
    query.done();
    return { page, username, mobile, status, createTime, deptId, roleId };
  }

  private excelContext(): ExcelWriteContext {
    return { dicts: this.dictUtils.session(), clock: this.clock };
  }

  /** UserController#exportUserList（@Validated UserPageReqVO，权限 system:user:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'username', type: 'string', required: false })
  @ApiQuery({ name: 'mobile', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'deptId', type: 'integer', required: false })
  @ApiQuery({ name: 'roleId', type: 'integer', required: false })
  @Route('GET', '/system/user/export-excel', requirePermission('system:user:export'))
  async exportUserList(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.userPageQuery(ctx);
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    sendExcel(response, await exportUserExcel(this.users, ts, ds, query, this.excelContext()));
  }

  /** UserController#importTemplate：没有 @PreAuthorize，只要求登录。 */
  @ApiFile()
  @Route('GET', '/system/user/get-import-template', AUTHENTICATED)
  async importTemplate(@Res() response: Response): Promise<void> {
    sendExcel(response, await exportUserImportTemplate(this.excelContext()));
  }

  /**
   * UserController#importExcel：`@RequestParam("file") MultipartFile` 必填，`updateSupport` 缺省 false；先绑定参数，再判定权限。
   * 没有 file 时 Spring 抛 MissingServletRequestPartException（不是 multipart 请求时 MultipartException），Java 没有单独处理，按系统异常。
   * 响应的 failureUsernames 按插入顺序写出，用 sendSuccessJson。
   */
  @ApiConsumes('multipart/form-data')
  @ApiBody({ schema: { type: 'object', required: ['file'], properties: { file: { type: 'string', format: 'binary' }, updateSupport: { type: 'boolean' } } } })
  @ApiQuery({ name: 'updateSupport', type: 'boolean', required: false })
  @Route('POST', '/system/user/import', requirePermission('system:user:import'))
  async importExcel(@Ctx() ctx: WebContext, @Req() request: Request, @Res() response: Response): Promise<void> {
    const file = formFile(request, 'file');
    if (file === null) {
      throw new SystemError('用户导入的请求里没有 file 文件部件');
    }
    // Spring 的 `@RequestParam` 先取同名文件，没有才取文本
    const updateSupportError = fileAsBooleanError(request, 'updateSupport');
    if (updateSupportError !== null) {
      throw updateSupportError;
    }
    const updateSupport = ctx.optionalBool('updateSupport') ?? false;
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    const rows = await readUserImportExcel(file.content, this.dictUtils.session());
    sendSuccessJson(request, response, await this.userImports.importUserList(ctx.client().operator, ts, ds, rows, updateSupport));
  }

  /** null 成员按 IN (NULL) 匹配不到行。 */
  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('GET', '/system/user/list', requirePermission('system:user:query'))
  async getUserList(@Ctx() ctx: WebContext): Promise<CommonResult<UserRespVO[]>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    const rows = await this.users.getUserList(ts, ds, ids.values);
    if (rows.length === 0) {
      return success([]);
    }
    const depts = await this.users.deptMap(ts, ds, rows);
    return success(rows.map((user) => userResp(user, depts)));
  }

  @ApiQuery({ name: 'deptId', type: 'integer', required: false })
  @Route('GET', '/system/user/list-all-simple', AUTHENTICATED)
  getSimpleUserListAll(@Ctx() ctx: WebContext): Promise<CommonResult<UserSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @ApiQuery({ name: 'deptId', type: 'integer', required: false })
  @Route('GET', '/system/user/simple-list', AUTHENTICATED)
  getSimpleUserList(@Ctx() ctx: WebContext): Promise<CommonResult<UserSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  private async simpleList(ctx: WebContext): Promise<CommonResult<UserSimpleRespVO[]>> {
    const deptId = ctx.optionalLong('deptId');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    const rows = await this.users.getUserListByStatus(ts, ds, CommonStatus.ENABLE, deptId);
    const depts = await this.users.deptMap(ts, ds, rows);
    return success(rows.map((user) => userSimple(user, depts)));
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/user/get', requirePermission('system:user:query'))
  async getUser(@Ctx() ctx: WebContext): Promise<CommonResult<UserRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    const user = await this.users.getUser(ts, ds, id);
    if (user === null) {
      return success(null);
    }
    return success(userResp(user, await this.users.deptMap(ts, ds, [user])));
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/user/get-simple', AUTHENTICATED)
  async getSimpleUser(@Ctx() ctx: WebContext): Promise<CommonResult<UserSimpleRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    const user = await this.users.getUser(ts, ds, id);
    if (user === null) {
      return success(null);
    }
    return success(userSimple(user, await this.users.deptMap(ts, ds, [user])));
  }

  /** 昵称为空白时返回空列表，否则去掉首尾空白后模糊匹配。 */
  @ApiQuery({ name: 'nickname', type: 'string' })
  @Route('GET', '/system/user/list-by-nickname', AUTHENTICATED)
  async getUserListByNickname(@Ctx() ctx: WebContext): Promise<CommonResult<UserSimpleRespVO[]>> {
    const nickname = ctx.requiredString('nickname');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    const trimmed = javaTrim(nickname);
    if (trimmed === '') {
      return success([]);
    }
    const rows = await this.users.getUserListByNickname(ts, ds, trimmed);
    const depts = await this.users.deptMap(ts, ds, rows);
    return success(rows.map((user) => userSimple(user, depts)));
  }
}
