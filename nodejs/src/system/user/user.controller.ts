import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { javaTrim } from '../../framework/common/util/string/string.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { DictService } from '../dict/dict.service.js';
import { DictTypes } from '../enums/index.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { AdminUserService } from './admin-user.service.js';
import {
  userResp,
  type UserRespVO,
  UserSaveReqVO,
  userSimple,
  type UserSimpleRespVO,
  UserUpdatePasswordReqVO,
  UserUpdateStatusReqVO,
} from './user.dto.js';

/** 导入、导出 Excel 在 Excel 阶段实现。 */
@Controller()
export class UserController {
  constructor(
    @Inject(AdminUserService) private readonly users: AdminUserService,
    @Inject(DictService) private readonly dicts: DictService,
  ) {}

  @Route('POST', '/system/user/create', requirePermission('system:user:create'))
  async createUser(@Ctx() ctx: WebContext, @JsonBody(UserSaveReqVO) req: UserSaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    return success(await this.users.createUserWithLog(ctx.operateRequest(), ts, ds, req));
  }

  @Route('PUT', '/system/user/update', requirePermission('system:user:update'))
  async updateUser(@Ctx() ctx: WebContext, @JsonBody(UserSaveReqVO) req: UserSaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.updateUser(ctx.operateRequest(), ts, ds, req);
    return success(true);
  }

  @Route('DELETE', '/system/user/delete', requirePermission('system:user:delete'))
  async deleteUser(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.deleteUser(ctx.operateRequest(), ts, ds, id);
    return success(true);
  }

  @Route('DELETE', '/system/user/delete-list', requirePermission('system:user:delete'))
  async deleteUserList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.deleteUserList(ctx.client().operator, ts, ds, ids);
    return success(true);
  }

  @Route('PUT', '/system/user/update-password', requirePermission('system:user:update-password'))
  async updateUserPassword(@Ctx() ctx: WebContext, @JsonBody(UserUpdatePasswordReqVO) req: UserUpdatePasswordReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    await this.users.updateUserPassword(ctx.operateRequest(), ts, ds, req.id as bigint, req.password as string);
    return success(true);
  }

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
  @Route('GET', '/system/user/page', requirePermission('system:user:query'))
  async getUserPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<UserRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const username = query.string('username');
    const mobile = query.string('mobile');
    const status = query.int('status');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    const deptId = query.long('deptId');
    const roleId = query.long('roleId');
    query.done();
    const ts = await ctx.tenantScope();
    const ds = await ctx.dataScope();
    const result = await this.users.getUserPage(ts, ds, { page, username, mobile, status, createTime, deptId, roleId });
    if (result.list.length === 0) {
      return success({ list: [], total: result.total });
    }
    const depts = await this.users.deptMap(ts, ds, result.list);
    return success({ list: result.list.map((user) => userResp(user, depts)), total: result.total });
  }

  /** null 成员按 IN (NULL) 匹配不到行。 */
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

  @Route('GET', '/system/user/list-all-simple', AUTHENTICATED)
  getSimpleUserListAll(@Ctx() ctx: WebContext): Promise<CommonResult<UserSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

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
