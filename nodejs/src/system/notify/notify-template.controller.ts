import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject } from '@nestjs/common';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { type BoundWithMap, JsonBodyWithJavaMap } from '../../framework/web/binding/map-body.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import {
  type NotifyTemplateRespVO,
  NotifyTemplateSaveReqVO,
  NotifyTemplateSendReqVO,
  type NotifyTemplateSimpleRespVO,
  templateResp,
} from './notify.dto.js';
import { NotifySendService } from './notify-send.service.js';
import { NotifyTemplateService } from './notify-template.service.js';

/**
 * NotifyTemplateController：管理后台 - 站内信模版。NotifyTemplateDO 标注 @TenantIgnore，模板的读写不带租户条件，
 * 所以这些接口只判定权限码；发送时消息写入当前请求的租户。
 */
@Controller()
export class NotifyTemplateController {
  constructor(
    @Inject(NotifyTemplateService) private readonly templates: NotifyTemplateService,
    @Inject(NotifySendService) private readonly sender: NotifySendService,
  ) {}

  @ApiBody({ type: NotifyTemplateSaveReqVO })
  @Route('POST', '/system/notify-template/create', requirePermission('system:notify-template:create'))
  async createNotifyTemplate(
    @Ctx() ctx: WebContext,
    @JsonBody(NotifyTemplateSaveReqVO) req: NotifyTemplateSaveReqVO,
  ): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.templates.createNotifyTemplate(ctx.client().operator, req));
  }

  @ApiBody({ type: NotifyTemplateSaveReqVO })
  @Route('PUT', '/system/notify-template/update', requirePermission('system:notify-template:update'))
  async updateNotifyTemplate(
    @Ctx() ctx: WebContext,
    @JsonBody(NotifyTemplateSaveReqVO) req: NotifyTemplateSaveReqVO,
  ): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.templates.updateNotifyTemplate(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/notify-template/delete', requirePermission('system:notify-template:delete'))
  async deleteNotifyTemplate(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.templates.deleteNotifyTemplate(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/notify-template/delete-list', requirePermission('system:notify-template:delete'))
  async deleteNotifyTemplateList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.templates.deleteNotifyTemplateList(ctx.client().operator, ids.values);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/notify-template/get', requirePermission('system:notify-template:query'))
  async getNotifyTemplate(@Ctx() ctx: WebContext): Promise<CommonResult<NotifyTemplateRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const template = await this.templates.getNotifyTemplate(id);
    return success(template === null ? null : templateResp(template));
  }

  /** NotifyTemplatePageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'code', type: 'string', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/notify-template/page', requirePermission('system:notify-template:query'))
  async getNotifyTemplatePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<NotifyTemplateRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const code = query.string('code');
    const name = query.string('name');
    const status = query.int('status');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    await ctx.authorize();
    const result = await this.templates.getNotifyTemplatePage({ page, code, name, status, createTime });
    return success({ list: result.list.map(templateResp), total: result.total });
  }

  @Route('GET', '/system/notify-template/list-all-simple', AUTHENTICATED)
  getSimpleNotifyTemplateListAll(@Ctx() ctx: WebContext): Promise<CommonResult<NotifyTemplateSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @Route('GET', '/system/notify-template/simple-list', AUTHENTICATED)
  getSimpleNotifyTemplateList(@Ctx() ctx: WebContext): Promise<CommonResult<NotifyTemplateSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  private async simpleList(ctx: WebContext): Promise<CommonResult<NotifyTemplateSimpleRespVO[]>> {
    await ctx.authorize();
    const templates = await this.templates.getNotifyTemplateListByStatus(CommonStatus.ENABLE);
    // Java 读整行：任何一行的 params 解析不了都按系统异常
    return success(templates.map(templateResp).map(({ id, name, code }) => ({ id, name, code })));
  }

  /** NotifyTemplateController#sendNotify：模板关闭时返回 null。 */
  @ApiBody({ type: NotifyTemplateSendReqVO })
  @Route('POST', '/system/notify-template/send-notify', requirePermission('system:notify-template:send-notify'))
  async sendNotify(
    @Ctx() ctx: WebContext,
    @JsonBodyWithJavaMap({ dto: NotifyTemplateSendReqVO, member: 'templateParams' }) body: BoundWithMap<NotifyTemplateSendReqVO>,
  ): Promise<CommonResult<bigint | null>> {
    const { dto, map } = body;
    const ts = await ctx.tenantScope();
    return success(
      await this.sender.sendSingleNotify(
        ts,
        ctx.client().operator,
        dto.userId as bigint,
        NotifySendService.sendUserType(dto.userType as number),
        dto.templateCode as string,
        map,
      ),
    );
  }
}
