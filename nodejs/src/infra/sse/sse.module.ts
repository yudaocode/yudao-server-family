/**
 * SSE 的装配（YudaoSseAutoConfiguration）：按 yudao.sse.enable 创建进程内的连接管理与心跳，登记 SSE 接口，供 system 注入
 * infra/api 的发送入口。全局模块。
 *
 * main.ts 取出 SSE_HUB 启动心跳；停止服务时先关闭长连接（Java 的 SseHeartbeatScheduler 生命周期先于 Web 服务的优雅停机）。
 */
import { type BeforeApplicationShutdown, type DynamicModule, Global, Inject, Injectable, Module } from '@nestjs/common';

import { SseHub, SSE_PATH } from '../../framework/sse/sse-hub.js';
import { SseSessionManager } from '../../framework/sse/sse-session.js';
import { withdrawRoutes } from '../../framework/web/route.js';
import { SSE_HUB, SseSenderApi } from '../api/sse-sender.api.js';
import { SseConnectController, SseController } from './sse.controller.js';

export interface SseModuleConfig {
  readonly enable: boolean;
  readonly heartbeatIntervalMs: number;
  readonly emitterTimeoutMs: number;
  readonly retryIntervalMs: number;
  readonly sendTimeoutMs: number;
  readonly maxSendFailures: number;
}

/** 停止服务时向全部 SSE 连接发 close SHUTDOWN。 */
@Injectable()
class SseLifecycle implements BeforeApplicationShutdown {
  constructor(@Inject(SSE_HUB) private readonly hub: SseHub | null) {}

  beforeApplicationShutdown(): void {
    this.hub?.shutdown();
  }
}

@Global()
@Module({})
export class SseModule {
  static forRoot(config: SseModuleConfig): DynamicModule {
    if (!config.enable) {
      withdrawRoutes([`${SSE_PATH}/connect`, `${SSE_PATH}/close`]);
    }
    const hub = config.enable ? new SseHub(new SseSessionManager(), config) : null;
    return {
      module: SseModule,
      controllers: config.enable ? [SseController, SseConnectController] : [SseController],
      providers: [{ provide: SSE_HUB, useValue: hub }, SseSenderApi, SseLifecycle],
      exports: [SSE_HUB, SseSenderApi],
    };
  }
}
