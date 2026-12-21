import { ApiBody, ApiOkResponse, ApiOperation, ApiQuery } from '@nestjs/swagger';
import { Controller, Inject, Req, Res } from '@nestjs/common';
import type { Request, Response } from 'express';

import { exception0, GlobalErrorCodes } from '../../framework/common/exception/service-exception.js';
import { SSE_PATH, type SseHub } from '../../framework/sse/sse-hub.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import { Field, length, notEmpty } from '../../framework/web/binding/dto.js';
import { JsonBody } from '../../framework/web/binding/request-body.js';
import { AUTHENTICATED, requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import type { WebSocketMessageSender } from '../../framework/websocket/websocket-sender.js';
import { SSE_HUB } from '../api/sse-sender.api.js';
import { WEBSOCKET_SENDER } from '../api/websocket-sender.api.js';

/** 演示消息的类型（SseController.DEMO_MESSAGE_TYPE）。 */
const DEMO_MESSAGE_TYPE = 'demo-sse-test';

/** SseDemoSendReqVO。 */
export class SseDemoSendReqVO {
  @Field('long')
  toUserId!: bigint | null;

  @Field('string', notEmpty('消息内容不能为空'), length(0, 500, '消息内容不能超过 500 个字符'))
  text!: string | null;
}

/** SseConfigRespVO（字段顺序同 Java）。 */
export interface SseConfigRespVO {
  sseEnabled: boolean;
  ssePath: string | null;
  sseHeartbeatInterval: number | null;
  sseRetryInterval: number | null;
  websocketEnabled: boolean;
}

/** infra 的 SseController：管理后台 - SSE 配置与演示（/admin-api/infra/sse/*），不论 SSE 是否开启都登记。 */
@Controller()
export class SseController {
  constructor(
    @Inject(SSE_HUB) private readonly hub: SseHub | null,
    @Inject(WEBSOCKET_SENDER) private readonly webSocketSender: WebSocketMessageSender | null,
  ) {}

  /** 只要求登录（没有 @PreAuthorize）；SSE 关闭时路径与间隔为 null。 */
  @Route('GET', '/infra/sse/get-config', AUTHENTICATED)
  getSseConfig(): CommonResult<SseConfigRespVO> {
    const hub = this.hub;
    return success({
      sseEnabled: hub !== null,
      ssePath: hub === null ? null : SSE_PATH,
      sseHeartbeatInterval: hub === null ? null : hub.options.heartbeatIntervalMs,
      sseRetryInterval: hub === null ? null : hub.options.retryIntervalMs,
      websocketEnabled: this.webSocketSender !== null,
    });
  }

  /** 先校验请求体、再判 infra:sse:send；SSE 关闭时 501。没有接收人时发给请求租户的全部管理员，返回事件编号。 */
  @ApiBody({ type: SseDemoSendReqVO })
  @Route('POST', '/infra/sse/send-demo', requirePermission('infra:sse:send'))
  async sendDemoMessage(@Ctx() ctx: WebContext, @JsonBody(SseDemoSendReqVO) req: SseDemoSendReqVO): Promise<CommonResult<string>> {
    const ts = await ctx.tenantScope();
    const hub = this.hub;
    if (hub === null) {
      throw exception0(GlobalErrorCodes.NOT_IMPLEMENTED.code, 'SSE 未开启，请配置 yudao.sse.enable=true');
    }
    const user = ctx.requireLoginUser();
    const content = { fromUserId: user.id, text: req.text, single: req.toUserId !== null };
    return success(await hub.sendObject({ tenantId: ts.id, userType: UserType.ADMIN, userId: req.toUserId }, DEMO_MESSAGE_TYPE, content));
  }
}

/**
 * starter 的 SseController：`/infra/sse/connect`、`/infra/sse/close`，不带 /admin-api 前缀，管理端与用户端共用；要求登录，
 * 不过租户守卫、没有 API 日志。只在 yudao.sse.enable=true 时登记。
 */
@Controller()
export class SseConnectController {
  constructor(@Inject(SSE_HUB) private readonly sseHub: SseHub | null) {}

  private get hub(): SseHub {
    const hub = this.sseHub;
    if (hub === null) {
      throw new Error('SSE 未开启时不应登记连接接口');
    }
    return hub;
  }

  @ApiOperation({ summary: '连接 SSE' })
  @ApiOkResponse({ content: { 'text/event-stream': { schema: { type: 'string' } } } })
  @ApiQuery({ name: 'clientId', type: 'string', required: false })
  @Route('GET', `${SSE_PATH}/connect`, AUTHENTICATED, { api: false })
  connect(@Req() request: Request, @Res() response: Response): void {
    this.hub.connect(request, response);
  }

  @ApiOperation({ summary: '关闭 SSE' })
  @ApiQuery({ name: 'connectionId', type: 'string' })
  @Route('POST', `${SSE_PATH}/close`, AUTHENTICATED, { api: false })
  close(@Ctx() ctx: WebContext): CommonResult<boolean> {
    const connectionId = ctx.requiredString('connectionId');
    return success(this.hub.closeConnection(ctx.requireLoginUser(), connectionId));
  }
}
