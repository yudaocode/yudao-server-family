/**
 * 供 system 调用的推送入口（Java WebSocketSenderApi、SseSenderApi）。WebSocket、SSE 关闭时什么也不做
 * （Java 的发送器 Bean 不存在时直接返回）。
 *
 * 发送必须给出租户：业务方传入当前请求的租户作用域，忽略租户的作用域直接报错，不会推给全部租户（Java 取
 * TenantContextHolder，忽略租户时为系统级广播）。
 */
import { Inject, Injectable } from '@nestjs/common';

import { SystemError } from '../../framework/exception/service-exception.js';
import type { SseHub } from '../../framework/push/sse-hub.js';
import type { WebSocketMessageSender } from '../../framework/push/websocket-sender.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';

/** 进程内的推送组件；对应开关关闭时为 null。 */
export interface PushSenders {
  readonly webSocket: WebSocketMessageSender | null;
  readonly sse: SseHub | null;
}

export const PUSH_SENDERS = Symbol('PUSH_SENDERS');

function tenantIdOf(ts: TenantScope): bigint {
  const id = ts.id;
  if (id === null) {
    throw new SystemError(`推送消息必须指定租户：${ts.toString()}`);
  }
  return id;
}

@Injectable()
export class WebSocketSenderApi {
  constructor(@Inject(PUSH_SENDERS) private readonly senders: PushSenders) {}

  /** sendObject(userType, messageType, content)：发给该租户这一用户类型的全部会话。 */
  sendObjectToUserType(ts: TenantScope, userType: number, messageType: string, content: unknown): void {
    const sender = this.senders.webSocket;
    if (sender === null) {
      return;
    }
    sender.sendObject({ tenantId: tenantIdOf(ts), userType }, messageType, content);
  }
}

@Injectable()
export class SseSenderApi {
  constructor(@Inject(PUSH_SENDERS) private readonly senders: PushSenders) {}

  /** sendObject(userType, messageType, content)：发给该租户这一用户类型的全部连接。 */
  sendObjectToUserType(ts: TenantScope, userType: number, messageType: string, content: unknown): void {
    const hub = this.senders.sse;
    if (hub === null) {
      return;
    }
    hub.sendObject({ tenantId: tenantIdOf(ts), userType }, messageType, content);
  }
}
