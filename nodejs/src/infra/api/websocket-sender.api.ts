/**
 * 供 system 调用的 WebSocket 发送入口（Java WebSocketSenderApi）。WebSocket 关闭时什么也不做（Java 的发送器 Bean 不存在）。
 *
 * 发送必须给出租户：业务方传入当前请求的租户作用域，忽略租户的作用域直接报错，不会推给全部租户（Java 取
 * TenantContextHolder，忽略租户时为系统级广播）。
 */
import { Inject, Injectable } from '@nestjs/common';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { WebSocketMessageSender } from '../../framework/websocket/websocket-sender.js';

/** 进程内的 WebSocket 发送器；yudao.websocket.enable=false 时为 null。 */
export const WEBSOCKET_SENDER = Symbol('WEBSOCKET_SENDER');

/** 推送的目标租户：忽略租户的作用域按系统异常。WebSocket 与 SSE 的发送入口共用。 */
export function pushTenantId(ts: TenantScope): bigint {
  const id = ts.id;
  if (id === null) {
    throw new SystemError(`推送消息必须指定租户：${ts.toString()}`);
  }
  return id;
}

@Injectable()
export class WebSocketSenderApi {
  constructor(@Inject(WEBSOCKET_SENDER) private readonly sender: WebSocketMessageSender | null) {}

  /** sendObject(userType, messageType, content)：发给该租户这一用户类型的全部会话。 */
  async sendObjectToUserType(ts: TenantScope, userType: number, messageType: string, content: unknown): Promise<void> {
    if (this.sender === null) {
      return;
    }
    await this.sender.sendObject({ tenantId: pushTenantId(ts), userType }, messageType, content);
  }
}
