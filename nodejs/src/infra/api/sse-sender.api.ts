/**
 * 供 system 调用的 SSE 发送入口（Java SseSenderApi）。SSE 关闭时什么也不做（Java SseSenderApiImpl 没有 SseMessageSender
 * 时直接返回）。租户要求同 WebSocketSenderApi。
 */
import { Inject, Injectable } from '@nestjs/common';

import type { SseHub } from '../../framework/sse/sse-hub.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { pushTenantId } from './websocket-sender.api.js';

/** 进程内的 SSE 连接与发送；yudao.sse.enable=false 时为 null。 */
export const SSE_HUB = Symbol('SSE_HUB');

@Injectable()
export class SseSenderApi {
  constructor(@Inject(SSE_HUB) private readonly hub: SseHub | null) {}

  /** sendObject(userType, messageType, content)：发给该租户这一用户类型的全部连接。 */
  async sendObjectToUserType(ts: TenantScope, userType: number, messageType: string, content: unknown): Promise<void> {
    if (this.hub === null) {
      return;
    }
    await this.hub.sendObject({ tenantId: pushTenantId(ts), userType }, messageType, content);
  }
}
