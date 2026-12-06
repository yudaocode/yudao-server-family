/**
 * 运行入口：读取配置 → 连接 MySQL 并只读检查表结构 → 连接 Redis → 加载验证码素材 → 装配 Nest 应用并监听。
 */
import 'reflect-metadata';

import type { AddressInfo } from 'node:net';

import { NestFactory } from '@nestjs/core';
import { ExpressAdapter, type NestExpressApplication } from '@nestjs/platform-express';
import express from 'express';

import { AppModule } from './app.module.js';
import { loadConfig } from './config.js';
import { CaptchaEngine } from './framework/captcha/captcha-engine.js';
import { createDataSource } from './framework/db/database.js';
import { findMissingSchema } from './framework/db/schema-check.js';
import { ZoneClock } from './framework/db/zone-clock.js';
import { configureLogger, getLogger, logListening, NestPinoLogger } from './framework/log/logger.js';
import { RedisCaptchaStore } from './framework/redis/captcha-store.js';
import { connectRedis } from './framework/redis/redis.js';
import { authenticateMiddleware, corsMiddleware, rawBodyMiddleware } from './framework/web/http-middleware.js';
import { SYSTEM_SCHEMA } from './system/schema.js';
import { SystemSecurityBackend } from './system/security/system-security.backend.js';

const logger = getLogger('main');

async function bootstrap(): Promise<void> {
  const config = loadConfig();
  configureLogger(config.logLevel);

  const dataSource = await createDataSource({ url: config.databaseUrl, poolSize: config.databaseMaxOpenConns });
  const missing = await findMissingSchema(dataSource, SYSTEM_SCHEMA);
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

  // 与 Spring 6 一致：路由区分大小写、不忽略尾随斜杠；请求体由自己的中间件读取，不用 body-parser
  const server = express();
  server.set('case sensitive routing', true);
  server.set('strict routing', true);
  server.disable('x-powered-by');
  const app = await NestFactory.create<NestExpressApplication>(
    AppModule.forRoot({
      dataSource,
      redis,
      clock: new ZoneClock(config.timeZone),
      captcha: engine,
      captchaEnable: config.captchaEnable,
    }),
    new ExpressAdapter(server),
    { bodyParser: false, logger: new NestPinoLogger() },
  );
  app.use(corsMiddleware());
  app.use(rawBodyMiddleware());
  app.use(authenticateMiddleware(app.get(SystemSecurityBackend)));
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
