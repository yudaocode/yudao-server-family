/**
 * WebSocket 的装配（YudaoWebSocketAutoConfiguration）：按 yudao.websocket.enable 创建进程内的会话管理、发送器与握手处理，
 * 供 system 注入 infra/api 的发送入口。全局模块。
 *
 * main.ts 取出 WEBSOCKET_HUB 接到 HTTP 服务上；停止服务时先关闭长连接（1001）。
 */
import { type BeforeApplicationShutdown, type DynamicModule, Global, Inject, Injectable, Module } from '@nestjs/common';

import { WebSocketHub } from '../../framework/websocket/websocket-hub.js';
import { WebSocketMessageSender } from '../../framework/websocket/websocket-sender.js';
import { WebSocketSessionManager } from '../../framework/websocket/websocket-session.js';
import { WEBSOCKET_SENDER, WebSocketSenderApi } from '../api/websocket-sender.api.js';
import { DemoWebSocketListener } from './demo-websocket.listener.js';

export interface WebSocketModuleConfig {
  readonly enable: boolean;
  readonly credentialCheckIntervalMs: number;
}

/** WebSocket 关闭时为 null。 */
export const WEBSOCKET_HUB = Symbol('WEBSOCKET_HUB');

/** 停止服务时关闭全部 WebSocket 会话（1001）。 */
@Injectable()
class WebSocketLifecycle implements BeforeApplicationShutdown {
  constructor(@Inject(WEBSOCKET_HUB) private readonly hub: WebSocketHub | null) {}

  async beforeApplicationShutdown(): Promise<void> {
    await this.hub?.shutdown();
  }
}

@Global()
@Module({})
export class WebSocketModule {
  static forRoot(config: WebSocketModuleConfig): DynamicModule {
    let sender: WebSocketMessageSender | null = null;
    let hub: WebSocketHub | null = null;
    if (config.enable) {
      const manager = new WebSocketSessionManager();
      sender = new WebSocketMessageSender(manager);
      hub = new WebSocketHub(manager, [new DemoWebSocketListener(sender)], {
        credentialCheckIntervalMs: config.credentialCheckIntervalMs,
      });
    }
    return {
      module: WebSocketModule,
      providers: [
        { provide: WEBSOCKET_SENDER, useValue: sender },
        { provide: WEBSOCKET_HUB, useValue: hub },
        WebSocketSenderApi,
        WebSocketLifecycle,
      ],
      exports: [WEBSOCKET_SENDER, WEBSOCKET_HUB, WebSocketSenderApi],
    };
  }
}
