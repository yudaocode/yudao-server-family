/** 真库集成：在本机临时端口装配完整应用，代码生成用例同时挂载生成的模块。 */
import 'reflect-metadata';

import type { INestApplication, Type } from '@nestjs/common';
import { NestFactory } from '@nestjs/core';
import { ExpressAdapter, type NestExpressApplication } from '@nestjs/platform-express';
import express from 'express';

import { AppModule } from '../../src/app.module.js';
import { ApiLogDispatcher } from '../../src/framework/apilog/dispatcher.js';
import { CaptchaEngine } from '../../src/framework/captcha/captcha-engine.js';
import { DEFAULT_ENCRYPTOR_PASSWORD, Encryptor } from '../../src/framework/db/encryptor.js';
import { RedisCaptchaStore } from '../../src/framework/redis/captcha-store.js';
import { apiLogMiddleware } from '../../src/framework/web/api-log.js';
import { installConnector } from '../../src/framework/web/http-firewall.js';
import { authenticateMiddleware, corsMiddleware, rawBodyMiddleware } from '../../src/framework/web/http-middleware.js';
import { SystemSecurityBackend } from '../../src/system/security/system-security.backend.js';
import { defaultSmsCodeConfig } from '../../src/system/sms/code/sms-code.config.js';
import { clock, type connect } from './support.js';

export async function startHttpApp(resources: Awaited<ReturnType<typeof connect>>, ...modules: Type<unknown>[]): Promise<INestApplication> {
  const { engine } = await CaptchaEngine.create({ type: 'blockPuzzle', waterMark: 'it' }, new RedisCaptchaStore(resources.redis));
  const server = express();
  server.set('case sensitive routing', true);
  server.set('strict routing', true);
  server.disable('x-powered-by');
  const root = AppModule.forRoot({
    dataSource: resources.dataSource,
    redis: resources.redis,
    clock,
    captcha: engine,
      jobCluster: false,
    captchaEnable: false,
    encryptor: new Encryptor(DEFAULT_ENCRYPTOR_PASSWORD),
    databaseUrl: process.env.YUDAO_TEST_DATABASE_URL ?? '',
    socialApiBaseOverride: '',
    smsCode: defaultSmsCodeConfig(100_000, 999_999),
    websocket: { enable: false, credentialCheckIntervalMs: 25_000 },
    sse: {
      enable: false,
      heartbeatIntervalMs: 25_000,
      emitterTimeoutMs: 1_800_000,
      retryIntervalMs: 5_000,
      sendTimeoutMs: 3_000,
      maxSendFailures: 3,
    },
  });
  const nest = await NestFactory.create<NestExpressApplication>(
    { ...root, imports: [...(root.imports ?? []), ...modules] },
    new ExpressAdapter(server),
    { bodyParser: false, logger: false },
  );
  installConnector(nest.getHttpServer(), server);
  nest.use(corsMiddleware());
  nest.use(apiLogMiddleware({ dispatcher: nest.get(ApiLogDispatcher), accessLogEnable: false }));
  nest.use(rawBodyMiddleware());
  nest.use(authenticateMiddleware(nest.get(SystemSecurityBackend)));
  await nest.listen(0, '127.0.0.1');
  return nest;
}
