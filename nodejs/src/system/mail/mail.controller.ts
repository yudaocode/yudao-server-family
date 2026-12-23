import { ApiBody, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Req, Res } from '@nestjs/common';
import type { Request, Response } from 'express';

import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import { type BoundWithMap, JsonBodyWithJavaMap } from '../../framework/web/binding/map-body.js';
import { sendSuccessJson } from '../../framework/web/json/json-response.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { SCHEMA_THEN_DATE_TIME_FORMAT } from '../../framework/web/binding/request-params.js';
import { UserService } from '../user/user.service.js';
import {
  accountResp,
  logResp,
  type MailAccountRespVO,
  MailAccountSaveReqVO,
  type MailAccountSimpleRespVO,
  type MailTemplateRespVO,
  MailTemplateSaveReqVO,
  MailTemplateSendReqVO,
  type MailTemplateSimpleRespVO,
  templateResp,
} from './mail.dto.js';
import { MailService, type UserMailLookup } from './mail.service.js';

@Controller()
export class MailAccountController {
  constructor(@Inject(MailService) private readonly mail: MailService) {}

  @ApiBody({ type: MailAccountSaveReqVO })
  @Route('POST', '/system/mail-account/create', requirePermission('system:mail-account:create'))
  async createMailAccount(@Ctx() ctx: WebContext, @JsonBody(MailAccountSaveReqVO) req: MailAccountSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.mail.createMailAccount(ctx.client().operator, req));
  }

  @ApiBody({ type: MailAccountSaveReqVO })
  @Route('PUT', '/system/mail-account/update', requirePermission('system:mail-account:update'))
  async updateMailAccount(@Ctx() ctx: WebContext, @JsonBody(MailAccountSaveReqVO) req: MailAccountSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.mail.updateMailAccount(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/mail-account/delete', requirePermission('system:mail-account:delete'))
  async deleteMailAccount(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.mail.deleteMailAccount(ctx.client().operator, id);
    return success(true);
  }

  /** null 成员匹配不到行。 */
  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/mail-account/delete-list', requirePermission('system:mail-account:delete'))
  async deleteMailAccountList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.mail.deleteMailAccountList(ctx.client().operator, ids.values);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/mail-account/get', requirePermission('system:mail-account:query'))
  async getMailAccount(@Ctx() ctx: WebContext): Promise<CommonResult<MailAccountRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const account = await this.mail.getMailAccount(id);
    return success(account === null ? null : accountResp(account));
  }

  /** MailAccountPageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'mail', type: 'string', required: false })
  @ApiQuery({ name: 'username', type: 'string', required: false })
  @Route('GET', '/system/mail-account/page', requirePermission('system:mail-account:query'))
  async getMailAccountPage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<MailAccountRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const mail = query.string('mail');
    const username = query.string('username');
    query.done();
    await ctx.authorize();
    const result = await this.mail.getMailAccountPage({ page, mail, username });
    return success({ list: result.list.map(accountResp), total: result.total });
  }

  @Route('GET', '/system/mail-account/list-all-simple', AUTHENTICATED)
  getSimpleMailAccountListAll(@Ctx() ctx: WebContext): Promise<CommonResult<MailAccountSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @Route('GET', '/system/mail-account/simple-list', AUTHENTICATED)
  getSimpleMailAccountList(@Ctx() ctx: WebContext): Promise<CommonResult<MailAccountSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  private async simpleList(ctx: WebContext): Promise<CommonResult<MailAccountSimpleRespVO[]>> {
    await ctx.authorize();
    const accounts = await this.mail.getMailAccountList();
    return success(accounts.map((account) => ({ id: account.id, mail: account.mail })));
  }
}

@Controller()
export class MailTemplateController {
  constructor(
    @Inject(MailService) private readonly mail: MailService,
    @Inject(UserService) private readonly users: UserService,
  ) {}

  @ApiBody({ type: MailTemplateSaveReqVO })
  @Route('POST', '/system/mail-template/create', requirePermission('system:mail-template:create'))
  async createMailTemplate(@Ctx() ctx: WebContext, @JsonBody(MailTemplateSaveReqVO) req: MailTemplateSaveReqVO): Promise<CommonResult<bigint>> {
    await ctx.authorize();
    return success(await this.mail.createMailTemplate(ctx.client().operator, req));
  }

  @ApiBody({ type: MailTemplateSaveReqVO })
  @Route('PUT', '/system/mail-template/update', requirePermission('system:mail-template:update'))
  async updateMailTemplate(@Ctx() ctx: WebContext, @JsonBody(MailTemplateSaveReqVO) req: MailTemplateSaveReqVO): Promise<CommonResult<boolean>> {
    await ctx.authorize();
    await this.mail.updateMailTemplate(ctx.client().operator, req);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('DELETE', '/system/mail-template/delete', requirePermission('system:mail-template:delete'))
  async deleteMailTemplate(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    await this.mail.deleteMailTemplate(ctx.client().operator, id);
    return success(true);
  }

  @ApiQuery({ name: 'ids', type: 'integer', isArray: true })
  @Route('DELETE', '/system/mail-template/delete-list', requirePermission('system:mail-template:delete'))
  async deleteMailTemplateList(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    await ctx.authorize();
    await this.mail.deleteMailTemplateList(ctx.client().operator, ids.values);
    return success(true);
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/mail-template/get', requirePermission('system:mail-template:query'))
  async getMailTemplate(@Ctx() ctx: WebContext): Promise<CommonResult<MailTemplateRespVO | null>> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const template = await this.mail.getMailTemplate(id);
    return success(template === null ? null : templateResp(template));
  }

  /** MailTemplatePageReqVO（@Valid）。 */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'status', type: 'integer', required: false })
  @ApiQuery({ name: 'code', type: 'string', required: false })
  @ApiQuery({ name: 'name', type: 'string', required: false })
  @ApiQuery({ name: 'accountId', type: 'integer', required: false })
  @ApiQuery({ name: 'createTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/mail-template/page', requirePermission('system:mail-template:query'))
  async getMailTemplatePage(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<MailTemplateRespVO>>> {
    const query = ctx.query();
    const page = query.page(true);
    const status = query.int('status');
    const code = query.string('code');
    const name = query.string('name');
    const accountId = query.long('accountId');
    const createTime = query.timeRange('createTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    await ctx.authorize();
    const result = await this.mail.getMailTemplatePage({ page, status, code, name, accountId, createTime });
    return success({ list: result.list.map(templateResp), total: result.total });
  }

  @Route('GET', '/system/mail-template/list-all-simple', AUTHENTICATED)
  getSimpleMailTemplateListAll(@Ctx() ctx: WebContext): Promise<CommonResult<MailTemplateSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  @Route('GET', '/system/mail-template/simple-list', AUTHENTICATED)
  getSimpleMailTemplateList(@Ctx() ctx: WebContext): Promise<CommonResult<MailTemplateSimpleRespVO[]>> {
    return this.simpleList(ctx);
  }

  private async simpleList(ctx: WebContext): Promise<CommonResult<MailTemplateSimpleRespVO[]>> {
    await ctx.authorize();
    const templates = await this.mail.getMailTemplateListByStatus(CommonStatus.ENABLE);
    // Java 读整行：任何一行的 params 解析不了都按系统异常
    return success(templates.map(templateResp).map(({ id, name, code }) => ({ id, name, code })));
  }

  /** MailTemplateController#sendMail：按当前管理员发送（getLoginUserId），管理员的邮箱按请求租户读取、不套数据权限。 */
  @ApiBody({ type: MailTemplateSendReqVO })
  @Route('POST', '/system/mail-template/send-mail', requirePermission('system:mail-template:send-mail'))
  async sendMail(
    @Ctx() ctx: WebContext,
    @JsonBodyWithJavaMap({ dto: MailTemplateSendReqVO, member: 'templateParams' }) body: BoundWithMap<MailTemplateSendReqVO>,
  ): Promise<CommonResult<bigint>> {
    const { dto, map } = body;
    await ctx.authorize();
    const ts = await ctx.tenantScope();
    const lookup: UserMailLookup = async (userId, userType) => {
      if (userType !== UserType.ADMIN) {
        return null; // 会员不在首版范围内
      }
      const user = await this.users.getUser(ts, userId);
      return user === null ? null : user.email;
    };
    const userId = ctx.loginUser === null ? null : ctx.loginUser.id;
    return success(
      await this.mail.sendSingleMailToAdmin(
        ctx.client().operator,
        userId,
        lookup,
        dto.toMails,
        dto.ccMails,
        dto.bccMails,
        dto.templateCode as string,
        map,
      ),
    );
  }
}

@Controller()
export class MailLogController {
  constructor(@Inject(MailService) private readonly mail: MailService) {}

  /**
   * MailLogPageReqVO（@Valid）。响应里的 templateParams 是 `Map<String, Object>`，按 Jackson 的文本写出，所以分页与详情用
   * `@Res()` 直接写响应。
   */
  @ApiQuery({ name: 'pageNo', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', type: 'integer', required: false })
  @ApiQuery({ name: 'userId', type: 'integer', required: false })
  @ApiQuery({ name: 'userType', type: 'integer', required: false })
  @ApiQuery({ name: 'toMail', type: 'string', required: false })
  @ApiQuery({ name: 'accountId', type: 'integer', required: false })
  @ApiQuery({ name: 'templateId', type: 'integer', required: false })
  @ApiQuery({ name: 'sendStatus', type: 'integer', required: false })
  @ApiQuery({ name: 'sendTime', type: 'string', isArray: true, required: false })
  @Route('GET', '/system/mail-log/page', requirePermission('system:mail-log:query'))
  async getMailLogPage(@Ctx() ctx: WebContext, @Req() request: Request, @Res() response: Response): Promise<void> {
    const query = ctx.query();
    const page = query.page(true);
    const userId = query.long('userId');
    const userType = query.int('userType');
    const toMail = query.string('toMail');
    const accountId = query.long('accountId');
    const templateId = query.long('templateId');
    const sendStatus = query.int('sendStatus');
    const sendTime = query.timeRange('sendTime', SCHEMA_THEN_DATE_TIME_FORMAT);
    query.done();
    await ctx.authorize();
    const result = await this.mail.getMailLogPage({ page, userId, userType, toMail, accountId, templateId, sendStatus, sendTime });
    sendSuccessJson(request, response, { list: result.list.map(logResp), total: result.total });
  }

  @ApiQuery({ name: 'id', type: 'integer' })
  @Route('GET', '/system/mail-log/get', requirePermission('system:mail-log:query'))
  async getMailLog(@Ctx() ctx: WebContext, @Req() request: Request, @Res() response: Response): Promise<void> {
    const id = ctx.requiredLong('id');
    await ctx.authorize();
    const log = await this.mail.getMailLog(id);
    sendSuccessJson(request, response, log === null ? null : logResp(log));
  }
}
