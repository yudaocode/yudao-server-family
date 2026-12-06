/**
 * WebSocket 与 SSE 的装配（YudaoWebSocketAutoConfiguration、YudaoSseAutoConfiguration）：按开关创建进程内的会话管理、
 * 发送器与心跳，登记 SSE 接口，供 system 注入 infra/api 的发送入口。全局模块。
 *
 * main.ts 取出 PUSH_SENDERS 与 WebSocketHub 接到 HTTP 服务上；停止服务时先关闭长连接（Java 的
 * SseHeartbeatScheduler 生命周期先于 Web 服务的优雅停机）。
 */
import { type BeforeApplicationShutdown, type DynamicModule, Global, Inject, Injectable, Module, type Provider } from '@nestjs/common';

import { SseHub, SSE_PATH } from '../../framework/push/sse-hub.js';
import { SseSessionManager } from '../../framework/push/sse-session.js';
import { WebSocketHub } from '../../framework/push/websocket-hub.js';
import { WebSocketMessageSender } from '../../framework/push/websocket-sender.js';
import { WebSocketSessionManager } from '../../framework/push/websocket-session.js';
import { withdrawRoutes } from '../../framework/web/route.js';
import { PUSH_SENDERS, type PushSenders, SseSenderApi, WebSocketSenderApi } from '../api/push-sender.api.js';
import { SseConnectController, SseController } from '../sse/sse.controller.js';
import { DemoWebSocketListener } from '../websocket/demo-websocket.listener.js';

export interface PushConfig {
  readonly websocket: { readonly enable: boolean; readonly credentialCheckIntervalMs: number };
  readonly sse: {
    readonly enable: boolean;
    readonly heartbeatIntervalMs: number;
    readonly emitterTimeoutMs: number;
    readonly retryIntervalMs: number;
    readonly sendTimeoutMs: number;
    readonly maxSendFailures: number;
  };
}

/** WebSocket 关闭时为 null。 */
export const WEBSOCKET_HUB = Symbol('WEBSOCKET_HUB');

interface PushComponents extends PushSenders {
  readonly webSocketHub: WebSocketHub | null;
}

function createComponents(config: PushConfig): PushComponents {
  let webSocket: WebSocketMessageSender | null = null;
  let webSocketHub: WebSocketHub | null = null;
  if (config.websocket.enable) {
    const manager = new WebSocketSessionManager();
    webSocket = new WebSocketMessageSender(manager);
    webSocketHub = new WebSocketHub(manager, [new DemoWebSocketListener(webSocket)], {
      credentialCheckIntervalMs: config.websocket.credentialCheckIntervalMs,
    });
  }
  const sse = config.sse.enable ? new SseHub(new SseSessionManager(), config.sse) : null;
  return { webSocket, sse, webSocketHub };
}

const COMPONENTS = Symbol('PUSH_COMPONENTS');

/** 停止服务时关闭长连接：SSE 发 close SHUTDOWN，WebSocket 发 1001。 */
@Injectable()
class PushLifecycle implements BeforeApplicationShutdown {
  constructor(@Inject(COMPONENTS) private readonly components: PushComponents) {}

  async beforeApplicationShutdown(): Promise<void> {
    this.components.sse?.shutdown();
    await this.components.webSocketHub?.shutdown();
  }
}

@Global()
@Module({})
export class PushModule {
  static forRoot(config: PushConfig): DynamicModule {
    if (!config.sse.enable) {
      withdrawRoutes([`${SSE_PATH}/connect`, `${SSE_PATH}/close`]);
    }
    const components = createComponents(config);
    const providers: Provider[] = [
      { provide: COMPONENTS, useValue: components },
      { provide: PUSH_SENDERS, useValue: { webSocket: components.webSocket, sse: components.sse } satisfies PushSenders },
      { provide: WEBSOCKET_HUB, useValue: components.webSocketHub },
      WebSocketSenderApi,
      SseSenderApi,
      PushLifecycle,
    ];
    return {
      module: PushModule,
      controllers: config.sse.enable ? [SseController, SseConnectController] : [SseController],
      providers,
      exports: [PUSH_SENDERS, WEBSOCKET_HUB, WebSocketSenderApi, SseSenderApi],
    };
  }
}
