import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Req, Res } from '@nestjs/common';
import type { Request, Response } from 'express';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { exception0, GlobalErrorCodes } from '../../framework/common/exception/service-exception.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { DictFrameworkUtils } from '../../framework/dict/dict-framework-utils.js';
import { sendExcel } from '../../framework/excel/excel-response.js';
import { type BoundWithMap, JsonBodyWithJavaMap } from '../../framework/web/binding/map-body.js';
import { sendSuccessJson } from '../../framework/web/json/json-response.js';
import { bodyMissing } from '../../framework/web/json/json-decode.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, PERMIT_ALL_TENANT_IGNORE, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { DATE_TIME_FORMAT_THEN_SCHEMA } from '../../framework/web/binding/request-params.js';
import { SmsChannelCode } from '../enums/sms-channel.js';
import {
  channelResp,
  logResp,
  type SmsChannelRespVO,
  SmsChannelSaveReqVO,
  type SmsChannelSimpleRespVO,
  type SmsTemplateRespVO,
  SmsTemplateSaveReqVO,
  SmsTemplateSendReqVO,
  type SmsTemplateSimpleRespVO,
  templateResp,
} from './sms.dto.js';
import { exportSmsLogExcel, exportSmsTemplateExcel } from './sms.excel.js';
import type { SmsLogPageQuery, SmsTemplatePageQuery } from './sms.repository.js';
import { SmsService } from './sms.service.js';

@Controller()
export class SmsChannelController {
  constructor(@Inject(SmsService) private readonly sms: SmsService) {}

  @ApiBody({ type: SmsChannelSaveReqVO })
  @Route('POST', '/system/sms-channel/create', requirePermission('system:sms-channel:create'))
  async createSmsChannel(@Ctx() ctx: WebContext, @JsonBody(SmsChannelSaveReqVO) req: SmsChannelSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.sms.createSmsChannel(ctx.client().operator, req));
  }

  @ApiBody({ type: SmsChannelSaveReqVO })
  @Route('PUT', '/system/sms-channel/update', requirePermission('system:sms-channel:update'))
  async updateSmsChannel(@Ctx() ctx: WebContext, @JsonBody(SmsChannelSaveReqVO) req: SmsChannelSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.sms.updateSmsChannel(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/sms-channel/delete', requirePermission('system:sms-channel:delete'))
  async deleteSmsChannel(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.sms.deleteSmsChannel(ctx.client().operator, id);
    return success(true);
  }

  /** null 成员匹配不到行。 */
  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/sms-channel/delete-list', requirePermission('system:sms-channel:delete'))
  async deleteSmsChannelList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.sms.deleteSmsChannelList(ctx.client().operator, ids.values);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/sms-channel/get', requirePermission('system:sms-channel:query'))
  async getSmsChannel(@Ctx() ctx: WebContext): Promise<CommonResult<SmsChannelRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const channel = await this.sms.getSmsChannel(id);
    return success(channel === null ? null : channelResp(channel));
  }

  /** SmsChannelPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'signature', type: 'string', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/sms-channel/page', requirePermission('system:sms-channel:query'))
  async getSmsChannelPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<SmsChannelRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const status = query.int('status');
    const signature = query.string('signature');
    const createTime = query.timeRange('createTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    query.done();
    await ctx.authorize();
    const result = await this.sms.getSmsChannelPage({ page, status, signature, createTime });
    return success({ list: result.list.map(channelResp), total: result.total });
  }

  @Route('GET', '/system/sms-channel/list-all-simple', AUTHENTICATED)
  getSimpleSmsChannelListAll(@Ctx() ctx: WebContext): Promise<CommonResult<SmsChannelSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @Route('GET', '/system/sms-channel/simple-list', AUTHENTICATED)
  getSimpleSmsChannelList(@Ctx() ctx: WebContext): Promise<CommonResult<SmsChannelSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  private async simpleList(ctx: WebContext): Promise<CommonResult<SmsChannelSimpleRespVO[]>> {
    await ctx.authorize();
    const channels = await this.sms.getSmsChannelList();
    return success(channels.map((channel) => ({ id: channel.id, signature: channel.signature, code: channel.code })));
  }
}

@Controller()
export class SmsTemplateController {
  constructor(
    @Inject(SmsService) private readonly sms: SmsService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiBody({ type: SmsTemplateSaveReqVO })
  @Route('POST', '/system/sms-template/create', requirePermission('system:sms-template:create'))
  async createSmsTemplate(@Ctx() ctx: WebContext, @JsonBody(SmsTemplateSaveReqVO) req: SmsTemplateSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.sms.createSmsTemplate(ctx.client().operator, req));
  }

  @ApiBody({ type: SmsTemplateSaveReqVO })
  @Route('PUT', '/system/sms-template/update', requirePermission('system:sms-template:update'))
  async updateSmsTemplate(@Ctx() ctx: WebContext, @JsonBody(SmsTemplateSaveReqVO) req: SmsTemplateSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.sms.updateSmsTemplate(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/sms-template/delete', requirePermission('system:sms-template:delete'))
  async deleteSmsTemplate(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.sms.deleteSmsTemplate(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/sms-template/delete-list', requirePermission('system:sms-template:delete'))
  async deleteSmsTemplateList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.sms.deleteSmsTemplateList(ctx.client().operator, ids.values);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/sms-template/get', requirePermission('system:sms-template:query'))
  async getSmsTemplate(@Ctx() ctx: WebContext): Promise<CommonResult<SmsTemplateRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const template = await this.sms.getSmsTemplate(id);
    return success(template === null ? null : templateResp(template));
  }

  /** SmsTemplatePageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'type', type: 'integer', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'code', type: 'string', required: false })
  @ApiQuery({ name: 'content', type: 'string', required: false })
  @ApiQuery({ name: 'apiTemplateId', type: 'string', required: false })
  @ApiQuery({ name: 'channelId', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/sms-template/page', requirePermission('system:sms-template:query'))
  async getSmsTemplatePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<SmsTemplateRespVO>>> {
    const query = this.smsTemplatePageQuery(ctx);
    await ctx.authorize();
    const result = await this.sms.getSmsTemplatePage(query);
    return success({ list: result.list.map(templateResp), total: result.total });
  }

  /** SmsTemplateController#exportSmsTemplateExcel（@Valid SmsTemplatePageReqVO，权限 system:sms-template:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'type', type: 'integer', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'code', type: 'string', required: false })
  @ApiQuery({ name: 'content', type: 'string', required: false })
  @ApiQuery({ name: 'apiTemplateId', type: 'string', required: false })
  @ApiQuery({ name: 'channelId', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/sms-template/export-excel', requirePermission('system:sms-template:export'))
  async exportSmsTemplateExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.smsTemplatePageQuery(ctx);
    await ctx.authorize();
    sendExcel(response, await exportSmsTemplateExcel(this.sms, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private smsTemplatePageQuery(ctx: WebContext): SmsTemplatePageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const type = query.int('type');
    const status = query.int('status');
    const code = query.string('code');
    const content = query.string('content');
    const apiTemplateId = query.string('apiTemplateId');
    const channelId = query.long('channelId');
    const createTime = query.timeRange('createTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    query.done();
    return { page, type, status, code, content, apiTemplateId, channelId, createTime };
  }

  @Route('GET', '/system/sms-template/list-all-simple', AUTHENTICATED)
  getSimpleSmsTemplateListAll(@Ctx() ctx: WebContext): Promise<CommonResult<SmsTemplateSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @Route('GET', '/system/sms-template/simple-list', AUTHENTICATED)
  getSimpleSmsTemplateList(@Ctx() ctx: WebContext): Promise<CommonResult<SmsTemplateSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  private async simpleList(ctx: WebContext): Promise<CommonResult<SmsTemplateSimpleRespVO[]>> {
    await ctx.authorize();
    const templates = await this.sms.getSmsTemplateListByStatus(CommonStatus.ENABLE);
    // Java 读整行：任何一行的 params 解析不了都按系统异常
    return success(templates.map(templateResp).map(({ id, name, code }) => ({ id, name, code })));
  }

  /** SmsTemplateController#sendSms：按管理员发送，userId 为 null。 */
  @ApiBody({ type: SmsTemplateSendReqVO })
  @Route('POST', '/system/sms-template/send-sms', requirePermission('system:sms-template:send-sms'))
  async sendSms(
    @Ctx() ctx: WebContext,
    @JsonBodyWithJavaMap({ dto: SmsTemplateSendReqVO, member: 'templateParams' }) body: BoundWithMap<SmsTemplateSendReqVO>,
  ): Promise<CommonResult<bigint>> {
    const { dto, map } = body;
    await ctx.authorize();
    return success(await this.sms.sendSingleSmsToAdmin(ctx.client().operator, dto.mobile as string, dto.templateCode as string, map));
  }
}

@Controller()
export class SmsLogController {
  constructor(
    @Inject(SmsService) private readonly sms: SmsService,
    @Inject(DictFrameworkUtils) private readonly dictUtils: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  /**
   * SmsLogPageReqVO（@Valid）。响应里的 templateParams 是 `Map<String, Object>`，按 Jackson 的文本写出，所以分页与详情用
   * `@Res()` 直接写响应。
   */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'channelId', type: 'integer', required: false })
  @ApiQuery({ name: 'templateId', type: 'integer', required: false })
  @ApiQuery({ name: 'mobile', type: 'string', required: false })
  @ApiQuery({ name: 'sendStatus', type: 'integer', required: false })
  @ApiQuery({ name: 'sendTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'receiveStatus', type: 'integer', required: false })
  @ApiQuery({ name: 'receiveTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/sms-log/page', requirePermission('system:sms-log:query'))
  async getSmsLogPage(@Ctx() ctx: WebContext, @Req() request: Request, @Res() response: Response): Promise<void> {
    const query = this.smsLogPageQuery(ctx);
    await ctx.authorize();
    const result = await this.sms.getSmsLogPage(query);
    sendSuccessJson(request, response, { list: result.list.map(logResp), total: result.total });
  }

  /** SmsLogController#exportSmsLogExcel（@Valid SmsLogPageReqVO，权限 system:sms-log:export）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'channelId', type: 'integer', required: false })
  @ApiQuery({ name: 'templateId', type: 'integer', required: false })
  @ApiQuery({ name: 'mobile', type: 'string', required: false })
  @ApiQuery({ name: 'sendStatus', type: 'integer', required: false })
  @ApiQuery({ name: 'sendTime', type: 'string', isArray: true, required: false })
  @ApiQuery({ name: 'receiveStatus', type: 'integer', required: false })
  @ApiQuery({ name: 'receiveTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/sms-log/export-excel', requirePermission('system:sms-log:export'))
  async exportSmsLogExcel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const query = this.smsLogPageQuery(ctx);
    await ctx.authorize();
    sendExcel(response, await exportSmsLogExcel(this.sms, query, { dicts: this.dictUtils.session(), clock: this.clock }));
  }

  private smsLogPageQuery(ctx: WebContext): SmsLogPageQuery {
    const query = ctx.query();
    const page = query.page(true);
    const channelId = query.long('channelId');
    const templateId = query.long('templateId');
    const mobile = query.string('mobile');
    const sendStatus = query.int('sendStatus');
    const sendTime = query.timeRange('sendTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    const receiveStatus = query.int('receiveStatus');
    const receiveTime = query.timeRange('receiveTime', DATE_TIME_FORMAT_THEN_SCHEMA);
    query.done();
    return { page, channelId, templateId, mobile, sendStatus, sendTime, receiveStatus, receiveTime };
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/sms-log/get', requirePermission('system:sms-log:query'))
  async getSmsLog(@Ctx() ctx: WebContext, @Req() request: Request, @Res() response: Response): Promise<void> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const log = await this.sms.getSmsLog(id);
    sendSuccessJson(request, response, log === null ? null : logResp(log));
  }
}

/** 回调请求体的上限。 */
const CALLBACK_BODY_LIMIT = 2 * 1024 * 1024;

@Controller()
export class SmsCallbackController {
  constructor(@Inject(SmsService) private readonly sms: SmsService) {}

  /**
   * SmsCallbackController（@TenantIgnore、@PermitAll）：阿里云、腾讯云用 ServletUtils.getBody（空请求体按空串交给解析，解析
   * 失败为系统异常）；华为云、七牛云用 `@RequestBody String`（空请求体报「请求参数类型错误: request body 缺失」）。表单 POST
   * 的请求体已由 API 日志按参数表读走（Java 的 ApiAccessLogFilter 同样先取参数）：`@RequestBody` 读到按参数表重新拼成的请求体，
   * getBody 读到空串。
   */
  private async receive(ctx: WebContext, channelCode: string, requiredBody: boolean): Promise<CommonResult<boolean>> {
    let text: string;
    const form = ctx.formPostBody();
    if (form !== null) {
      if (requiredBody && form === '') {
        throw bodyMissing();
      }
      text = requiredBody ? form : '';
    } else {
      const body = ctx.rawBody();
      if (body.overflow || body.bytes.length > CALLBACK_BODY_LIMIT) {
        throw exception0(GlobalErrorCodes.BAD_REQUEST.code, '请求体过大，请调整后重试');
      }
      if (requiredBody && body.bytes.length === 0) {
        throw bodyMissing();
      }
      text = body.bytes.toString('utf8');
    }
    await this.sms.receiveSmsStatus(channelCode, text);
    return success(true);
  }

  @ApiBody({ schema: {}, required: false })
  @Route('POST', '/system/sms/callback/aliyun', PERMIT_ALL_TENANT_IGNORE)
  receiveAliyunSmsStatus(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    return this.receive(ctx, SmsChannelCode.ALIYUN, false);
  }

  @ApiBody({ schema: {}, required: false })
  @Route('POST', '/system/sms/callback/tencent', PERMIT_ALL_TENANT_IGNORE)
  receiveTencentSmsStatus(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    return this.receive(ctx, SmsChannelCode.TENCENT, false);
  }

  @ApiBody({ schema: {}, required: true })
  @Route('POST', '/system/sms/callback/huawei', PERMIT_ALL_TENANT_IGNORE)
  receiveHuaweiSmsStatus(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    return this.receive(ctx, SmsChannelCode.HUAWEI, true);
  }

  @ApiBody({ schema: {}, required: true })
  @Route('POST', '/system/sms/callback/qiniu', PERMIT_ALL_TENANT_IGNORE)
  receiveQiniuSmsStatus(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    return this.receive(ctx, SmsChannelCode.QINIU, true);
  }
}
