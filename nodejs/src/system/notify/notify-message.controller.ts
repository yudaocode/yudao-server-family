import { ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Req, Res } from '@nestjs/common';
import type { Request, Response } from 'express';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import { defaultIntParam } from '../../framework/web/binding/default-param.js';
import { sendSuccessJson } from '../../framework/web/json/json-response.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { messageResp } from './notify.dto.js';
import { NotifyMessageService } from './notify-message.service.js';

/** NotifyMessageController 里「我的站内信」默认的未读列表条数（`@RequestParam(defaultValue = "10")`）。 */
const DEFAULT_UNREAD_SIZE = 10;

/**
 * NotifyMessageController：管理后台 - 我的站内信。响应里的 templateParams 是 `Map<String, Object>`，按 Jackson 的文本写出
 * （键顺序、数字原文），所以带它的接口用 `@Res()` 直接写响应（见 framework/web/json/json-response.ts）。
 */
@Controller()
export class NotifyMessageController {
  constructor(@Inject(NotifyMessageService) private readonly messages: NotifyMessageService) {}

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/notify-message/get', requirePermission('system:notify-message:query'))
  async getNotifyMessage(@Ctx() ctx: WebContext, @Req() request: Request, @Res() response: Response): Promise<void> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const message = await this.messages.getNotifyMessage(ts, id);
    sendSuccessJson(request, response, message === null ? null : messageResp(message));
  }

  /** NotifyMessagePageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userId', type: 'integer', required: false })
  @ApiQuery({ name: 'userType', type: 'integer', required: false })
  @ApiQuery({ name: 'templateCode', type: 'string', required: false })
  @ApiQuery({ name: 'templateType', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/notify-message/page', requirePermission('system:notify-message:query'))
  async getNotifyMessagePage(@Ctx() ctx: WebContext, @Req() request: Request, @Res() response: Response): Promise<void> {
    const query = ctx.query();
    const page = query.page(true);
    const userId = query.long('userId');
    const userType = query.int('userType');
    const templateCode = query.string('templateCode');
    const templateType = query.int('templateType');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    const ts = await ctx.tenantScope();
    const result = await this.messages.getNotifyMessagePage(ts, { page, userId, userType, templateCode, templateType, createTime });
    sendSuccessJson(request, response, { list: result.list.map(messageResp), total: result.total });
  }

  /** NotifyMessageMyPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'readStatus', type: 'boolean', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/notify-message/my-page', AUTHENTICATED)
  async getMyMyNotifyMessagePage(@Ctx() ctx: WebContext, @Req() request: Request, @Res() response: Response): Promise<void> {
    const query = ctx.query();
    const page = query.page(true);
    const readStatus = query.bool('readStatus');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    const ts = await ctx.tenantScope();
    const result = await this.messages.getMyNotifyMessagePage(ts, { page, readStatus, createTime }, ctx.requireLoginUser().id, UserType.ADMIN);
    sendSuccessJson(request, response, { list: result.list.map(messageResp), total: result.total });
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('PUT', '/system/notify-message/update-read', AUTHENTICATED)
  async updateNotifyMessageRead(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    if (ids.empty) {
      // updateListRead 的 `in(id, ids)` 对空集合（`ids=`）生成 `IN ()`，数据库报语法错误
      throw new SystemError('标记已读的编号集合为空，生成的 IN () 语法错误');
    }
    await this.messages.updateNotifyMessageRead(ts, ctx.client().operator, ids.values, ctx.requireLoginUser().id, UserType.ADMIN);
    return success(true);
  }

  @Route('PUT', '/system/notify-message/update-all-read', AUTHENTICATED)
  async updateAllNotifyMessageRead(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.messages.updateAllNotifyMessageRead(ts, ctx.client().operator, ctx.requireLoginUser().id, UserType.ADMIN);
    return success(true);
  }

  /**
   * `@RequestParam(name = "size", defaultValue = "10") Integer size`：缺省、空串或只有空白时取 10，重复参数的规则见
   * `defaultInt`；负数由 selectListLimitN 拒绝（系统异常）。
   */
  @ApiQuery({ name: 'size', type: 'integer', required: false })
  @Route('GET', '/system/notify-message/get-unread-list', AUTHENTICATED)
  async getUnreadNotifyMessageList(@Ctx() ctx: WebContext, @Req() request: Request, @Res() response: Response): Promise<void> {
    const size = defaultIntParam(request, 'size', DEFAULT_UNREAD_SIZE);
    const ts = await ctx.tenantScope();
    const list = await this.messages.getUnreadNotifyMessageList(ts, ctx.requireLoginUser().id, UserType.ADMIN, size);
    sendSuccessJson(request, response, list.map(messageResp));
  }

  @Route('GET', '/system/notify-message/get-unread-count', AUTHENTICATED)
  async getUnreadNotifyMessageCount(@Ctx() ctx: WebContext): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.messages.getUnreadNotifyMessageCount(ts, ctx.requireLoginUser().id, UserType.ADMIN));
  }
}
