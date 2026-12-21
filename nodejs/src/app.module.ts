/**
 * 应用装配：核心资源（数据源、Redis、时钟、验证码引擎、配置）由 main.ts 创建后全局提供，业务模块按依赖方向导入。
 * 守卫、过滤器与拦截器在这里注册为全局组件。
 */
import { type DynamicModule, Global, Module } from '@nestjs/common';
import { APP_FILTER, APP_GUARD, APP_INTERCEPTOR } from '@nestjs/core';
import { DataSource } from 'typeorm';

import { CaptchaEngine } from './framework/captcha/captcha-engine.js';
import { Encryptor } from './framework/db/encryptor.js';
import { ZoneClock } from './framework/db/zone-clock.js';
import { IDEMPOTENT_STORE, RedisIdempotentStore } from './framework/protection/idempotent/idempotent-store.js';
import { IdempotentInterceptor } from './framework/protection/idempotent/idempotent.interceptor.js';
import { RATE_LIMITER_STORE, RedisRateLimiterStore } from './framework/protection/ratelimiter/rate-limiter-store.js';
import { RateLimiterInterceptor } from './framework/protection/ratelimiter/rate-limiter.interceptor.js';
import { REDIS_CLIENT, type RedisClient } from './framework/redis/redis.js';
import { GlobalExceptionFilter, WireInterceptor } from './framework/web/exception/exception-filter.js';
import { PendingPermissionInterceptor, SecurityGuard } from './framework/web/security-guard.js';
import { MASTER_DATABASE_URL } from './infra/datasource/data-source-config.service.js';
import { InfraModule } from './infra/infra.module.js';
import { JobModule } from './infra/job/job.module.js';
import { SseModule, type SseModuleConfig } from './infra/sse/sse.module.js';
import { WebSocketModule, type WebSocketModuleConfig } from './infra/websocket/websocket.module.js';
import { CAPTCHA_ENABLE } from './system/auth/auth.service.js';
import { DictFrameworkModule } from './system/dict/dict-framework.module.js';
import { SMS_CODE_CONFIG, type SmsCodeConfig } from './system/sms/code/sms-code.config.js';
import { SOCIAL_API_BASE_OVERRIDE } from './system/social/social.service.js';
import { SystemModule } from './system/system.module.js';

export interface AppResources {
  readonly dataSource: DataSource;
  readonly jobCluster: boolean;
  readonly redis: RedisClient;
  readonly clock: ZoneClock;
  readonly captcha: CaptchaEngine;
  readonly captchaEnable: boolean;
  /** 加密字段的 AES 密钥（EncryptTypeHandler）。 */
  readonly encryptor: Encryptor;
  /** 本服务的 YUDAO_DATABASE_URL，数据源配置把它展示为编号 0 的主库。 */
  readonly databaseUrl: string;
  /** 测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE，默认空串。 */
  readonly socialApiBaseOverride: string;
  /** yudao.sms-code.*。 */
  readonly smsCode: SmsCodeConfig;
  /** WebSocket 与 SSE 的开关和参数。 */
  readonly websocket: WebSocketModuleConfig;
  readonly sse: SseModuleConfig;
}

@Global()
@Module({})
class CoreModule {
  static forRoot(resources: AppResources): DynamicModule {
    const providers = [
      { provide: DataSource, useValue: resources.dataSource },
      { provide: REDIS_CLIENT, useValue: resources.redis },
      { provide: ZoneClock, useValue: resources.clock },
      { provide: CaptchaEngine, useValue: resources.captcha },
      { provide: CAPTCHA_ENABLE, useValue: resources.captchaEnable },
      { provide: Encryptor, useValue: resources.encryptor },
      { provide: MASTER_DATABASE_URL, useValue: resources.databaseUrl },
      { provide: SOCIAL_API_BASE_OVERRIDE, useValue: resources.socialApiBaseOverride },
      { provide: SMS_CODE_CONFIG, useValue: resources.smsCode },
      // @RateLimiter、@Idempotent 的 Redis 存储（yudao-spring-boot-starter-protection）
      { provide: RATE_LIMITER_STORE, useValue: new RedisRateLimiterStore(resources.redis) },
      { provide: IDEMPOTENT_STORE, useValue: new RedisIdempotentStore(resources.redis) },
    ];
    return { module: CoreModule, providers, exports: providers.map((provider) => provider.provide) };
  }
}

@Module({})
export class AppModule {
  static forRoot(resources: AppResources): DynamicModule {
    return {
      module: AppModule,
      imports: [
        CoreModule.forRoot(resources),
        WebSocketModule.forRoot(resources.websocket),
        SseModule.forRoot(resources.sse),
        JobModule.forRoot(resources.jobCluster),
        DictFrameworkModule,
        InfraModule,
        SystemModule,
      ],
      providers: [
        { provide: APP_GUARD, useClass: SecurityGuard },
        { provide: APP_FILTER, useClass: GlobalExceptionFilter },
        { provide: APP_INTERCEPTOR, useClass: PendingPermissionInterceptor },
        // 限流（RateLimiterAspect @Before）先于幂等（IdempotentAspect @Around），都在权限判定之后
        { provide: APP_INTERCEPTOR, useClass: RateLimiterInterceptor },
        { provide: APP_INTERCEPTOR, useClass: IdempotentInterceptor },
        { provide: APP_INTERCEPTOR, useClass: WireInterceptor },
      ],
    };
  }
}
