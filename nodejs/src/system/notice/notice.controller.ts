import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { exception0, GlobalErrorCodes, SystemError } from '../../framework/common/exception/service-exception.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { SseSenderApi } from '../../infra/api/sse-sender.api.js';
import { WebSocketSenderApi } from '../../infra/api/websocket-sender.api.js';
import { noticePushContent, noticeResp, type NoticeRespVO, NoticeSaveReqVO } from './notice.dto.js';
import { NoticeService } from './notice.service.js';

/** 推送方式（NoticeController.TRANSPORT_WEBSOCKET、TRANSPORT_SSE），区分大小写。 */
const TRANSPORT_WEBSOCKET = 'WEBSOCKET';
const TRANSPORT_SSE = 'SSE';

/** NoticeController：管理后台 - 通知公告。 */
@Controller()
export class NoticeController {
  constructor(
    @Inject(NoticeService) private readonly notices: NoticeService,
    @Inject(WebSocketSenderApi) private readonly webSocketSender: WebSocketSenderApi,
    @Inject(SseSenderApi) private readonly sseSender: SseSenderApi,
  ) {}

  @ApiBody({ type: NoticeSaveReqVO })
  @Route('POST', '/system/notice/create', requirePermission('system:notice:create'))
  async createNotice(@Ctx() ctx: WebContext, @JsonBody(NoticeSaveReqVO) req: NoticeSaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.notices.createNotice(ts, ctx.client().operator, req));
  }

  @ApiBody({ type: NoticeSaveReqVO })
  @Route('PUT', '/system/notice/update', requirePermission('system:notice:update'))
  async updateNotice(@Ctx() ctx: WebContext, @JsonBody(NoticeSaveReqVO) req: NoticeSaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.notices.updateNotice(ts, ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/notice/delete', requirePermission('system:notice:delete'))
  async deleteNotice(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.notices.deleteNotice(ts, ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/notice/delete-list', requirePermission('system:notice:delete'))
  async deleteNoticeList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.notices.deleteNoticeList(ts, ctx.client().operator, ids.values);
    return success(true);
  }

  /** NoticePageReqVO（@Validated）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'title', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @Route('GET', '/system/notice/page', requirePermission('system:notice:query'))
  async getNoticePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<NoticeRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const title = query.string('title');
    const status = query.int('status');
    query.done();
    const ts = await ctx.tenantScope();
    const result = await this.notices.getNoticePage(ts, { page, title, status });
    return success({ list: result.list.map(noticeResp), total: result.total });
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/notice/get', requirePermission('system:notice:query'))
  async getNotice(@Ctx() ctx: WebContext): Promise<CommonResult<NoticeRespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const notice = await this.notices.getNotice(ts, id);
    return success(notice === null ? null : noticeResp(notice));
  }

  /**
   * NoticeController#push：先查当前租户的公告（不存在时 hutool Assert.notNull 抛 IllegalArgumentException，按系统异常），
   * 再看 transport（@RequestParam defaultValue：缺参或空串为 WEBSOCKET，多个值逗号连接，区分大小写），其它值 400；
   * 按 NoticeDO 发给请求租户的全部在线管理员。没有事务，查到即同步发送；对应的推送方式关闭时不发送、照常成功。
   */
  @ApiQuery({ name: 'id', type: 'integer' })
  @ApiQuery({ name: 'transport', type: 'string', required: false })
  @Route('POST', '/system/notice/push', requirePermission('system:notice:update'))
  async pushNotice(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const transportParam = ctx.optionalString('transport');
    const transport = transportParam === null || transportParam === '' ? TRANSPORT_WEBSOCKET : transportParam;
    const ts = await ctx.tenantScope();
    const notice = await this.notices.getNotice(ts, id);
    if (notice === null) {
      throw new SystemError('公告不能为空');
    }
    const content = noticePushContent(notice);
    if (transport === TRANSPORT_SSE) {
      await this.sseSender.sendObjectToUserType(ts, UserType.ADMIN, 'notice-push', content);
    } else if (transport === TRANSPORT_WEBSOCKET) {
      await this.webSocketSender.sendObjectToUserType(ts, UserType.ADMIN, 'notice-push', content);
    } else {
      throw exception0(GlobalErrorCodes.BAD_REQUEST.code, '推送方式必须是 WEBSOCKET 或 SSE');
    }
    return success(true);
  }
}
