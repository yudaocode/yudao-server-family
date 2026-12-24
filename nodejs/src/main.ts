/**
 * 运行入口：读取配置 → 连接 MySQL 并只读检查表结构 → 连接 Redis → 加载验证码素材 → 装配 Nest 应用并监听。
 */
import 'reflect-metadata';

import type { Server } from 'node:http';
import type { AddressInfo } from 'node:net';

import { NestFactory } from '@nestjs/core';
import { ExpressAdapter, type NestExpressApplication } from '@nestjs/platform-express';
import express from 'express';

import { AppModule } from './app.module.js';
import { loadConfig } from './config.js';
import { ApiLogDispatcher } from './framework/apilog/dispatcher.js';
import { CaptchaEngine } from './framework/captcha/captcha-engine.js';
import { createDataSource } from './framework/db/database.js';
import { findMissingSchema } from './framework/db/schema-check.js';
import { ZoneClock } from './framework/db/zone-clock.js';
import { configureLogger, getLogger, logListening, NestPinoLogger } from './framework/config/logger.js';
import { RedisCaptchaStore } from './framework/redis/captcha-store.js';
import { connectRedis } from './framework/redis/redis.js';
import type { SseHub } from './framework/sse/sse-hub.js';
import { registerOpenAPI } from './framework/web/openapi.js';
import { apiLogMiddleware } from './framework/web/api-log.js';
import { installConnector } from './framework/web/http-firewall.js';
import { authenticateMiddleware, corsMiddleware, rawBodyMiddleware } from './framework/web/http-middleware.js';
import type { WebSocketMessageSender } from './framework/websocket/websocket-sender.js';
import { WEBSOCKET_SENDER } from './infra/api/websocket-sender.api.js';
import type { WebSocketHub } from './framework/websocket/websocket-hub.js';
import { SSE_HUB } from './infra/api/sse-sender.api.js';
import { INFRA_SCHEMA } from './infra/schema.js';
import { WEBSOCKET_HUB } from './infra/websocket/websocket.module.js';
import { SYSTEM_SCHEMA } from './system/schema.js';
import { SystemSecurityBackend } from './system/security/system-security.backend.js';
import { defaultSmsCodeConfig } from './system/sms/code/sms-code.config.js';

const logger = getLogger('main');

async function bootstrap(): Promise<void> {
  const config = loadConfig();
  configureLogger(config.logLevel);

  const dataSource = await createDataSource({ url: config.databaseUrl, poolSize: config.databaseMaxOpenConns });
  const missing = await findMissingSchema(dataSource, { ...INFRA_SCHEMA, ...SYSTEM_SCHEMA });
  if (missing.length > 0) {
    throw new Error(`数据库缺少需要的表或列：${missing.join(', ')}`);
  }
  const redis = await connectRedis(config.redisUrl, (error) => logger.error({ err: error }, 'Redis 连接错误'));
  const { engine, missing: missingGlyphs } = await CaptchaEngine.create(
    { type: config.captchaType, waterMark: config.captchaWaterMark },
    new RedisCaptchaStore(redis),
  );
  if (missingGlyphs.length > 0) {
    logger.warn({ chars: missingGlyphs.join('') }, '验证码水印字体缺少字形，这些字符会画成方框');
  }

  if (config.socialApiBaseOverride !== '') {
    logger.warn({ env: 'YUDAO_SOCIAL_API_BASE_OVERRIDE' }, '社交平台请求改发到本机测试地址，只用于测试');
  }

  // 与 Spring 6 一致：路由区分大小写、不忽略尾随斜杠；请求体由自己的中间件读取，不用 body-parser
  const server = express();
  server.set('case sensitive routing', true);
  server.set('strict routing', true);
  server.disable('x-powered-by');
  const app = await NestFactory.create<NestExpressApplication>(
    AppModule.forRoot({
      dataSource,
      redis,
      jobCluster: config.jobCluster,
      clock: new ZoneClock(config.timeZone),
      captcha: engine,
      captchaEnable: config.captchaEnable,
      encryptor: config.encryptor,
      databaseUrl: config.databaseUrl,
      socialApiBaseOverride: config.socialApiBaseOverride,
      smsCode: defaultSmsCodeConfig(config.smsCode.beginCode, config.smsCode.endCode),
      websocket: config.websocket,
      sse: config.sse,
    }),
    new ExpressAdapter(server),
    { bodyParser: false, logger: new NestPinoLogger() },
  );
  const httpServer = app.getHttpServer() as Server;
  const listener = installConnector(httpServer, server);
  app.use(corsMiddleware());
  app.use(apiLogMiddleware({ dispatcher: app.get(ApiLogDispatcher), accessLogEnable: config.accessLogEnable }));
  app.use(rawBodyMiddleware());
  app.use(authenticateMiddleware(app.get(SystemSecurityBackend)));
  // /infra/ws 的握手在认证之后、Nest 路由之前（Spring Security 对它整体放行，不过租户守卫与 API 日志）
  const webSocketHub = app.get<WebSocketHub | null>(WEBSOCKET_HUB);
  if (webSocketHub !== null) {
    app.use(webSocketHub.middleware());
    webSocketHub.attach(httpServer, listener);
  }
  if (config.openAPIEnable) {
    registerOpenAPI(app, server, webSocketHub !== null);
  }
  const sse = app.get<SseHub | null>(SSE_HUB);
  await app.get<WebSocketMessageSender | null>(WEBSOCKET_SENDER)?.subscribe(config.websocketSender, redis);
  await sse?.subscribe(config.sseSender, redis);
  sse?.start();
  app.enableShutdownHooks();

  await app.listen(config.port, config.host);
  const address = app.getHttpServer().address() as AddressInfo;
  const host = address.family === 'IPv6' ? `[${address.address}]` : address.address;
  logListening(`${host}:${address.port}`);
}

bootstrap().catch((error: unknown) => {
  logger.error({ err: error }, '启动失败');
  process.exitCode = 1;
  setTimeout(() => process.exit(1), 100).unref();
});
