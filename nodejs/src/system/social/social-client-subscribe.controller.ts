import { ApiBody, ApiOkResponse } from '@nestjs/swagger';
import { Controller, Inject, Res } from '@nestjs/common';
import type { Response } from 'express';

import { JsonBody } from '../../framework/web/binding/request-body.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { SocialWxaSubscribeMessageSendReqDTO, toMessageMap } from './social-wxa.dto.js';
import { SocialWxaService } from './social-wxa.service.js';

@Controller()
export class SocialClientSubscribeController {
  constructor(@Inject(SocialWxaService) private readonly wxa: SocialWxaService) {}

  /**
   * SocialClientController#sendSubscribeMessage（用于测试）：@RequestBody 没有 @Valid，不校验字段；方法返回 void，成功时
   * HTTP 200、空响应体（不是 CommonResult），所以用 `@Res()` 写出，写出前先判定权限码。
   */
  @ApiOkResponse({ description: '成功时响应体为空' })
  @ApiBody({ type: SocialWxaSubscribeMessageSendReqDTO })
  @Route('POST', '/system/social-client/send-subscribe-message', requirePermission('system:social-client:query'))
  async sendSubscribeMessage(
    @Ctx() ctx: WebContext,
    @JsonBody(SocialWxaSubscribeMessageSendReqDTO) req: SocialWxaSubscribeMessageSendReqDTO,
    @Res() response: Response,
  ): Promise<void> {
    const messages = toMessageMap(req.messages);
    const ts = await ctx.tenantScope();
    await this.wxa.sendWxaSubscribeMessage(ts, {
      userId: req.userId,
      userType: req.userType,
      templateTitle: req.templateTitle,
      page: req.page,
      messages,
    });
    response.status(200).end();
  }
}
