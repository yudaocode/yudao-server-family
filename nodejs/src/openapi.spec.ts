import 'reflect-metadata';

import { Module } from '@nestjs/common';
import { NestFactory } from '@nestjs/core';
import { ExpressAdapter } from '@nestjs/platform-express';
import type { OpenAPIObject } from '@nestjs/swagger';
import express from 'express';
import { expect, it } from 'vitest';

import { registerOpenAPI } from './framework/web/openapi.js';
import { registeredRoutes } from './framework/web/route.js';
import { AuthQrcodeService } from './system/auth/auth-qrcode.service.js';
import { AuthController } from './system/auth/auth.controller.js';
import { AuthService } from './system/auth/auth.service.js';

// 只装配真实控制器的路由和文档，不访问令牌库或 Redis。
@Module({
  controllers: [AuthController],
  providers: [
    { provide: AuthService, useValue: {} },
    { provide: AuthQrcodeService, useValue: {} },
  ],
})
class AuthDocsModule {}

it('匿名读取登录文档，查询参数、租户和令牌要求与控制器一致', async () => {
  const server = express();
  const app = await NestFactory.create(AuthDocsModule, new ExpressAdapter(server), { logger: false, abortOnError: false });
  try {
    registerOpenAPI(app, server, false);
    await app.listen(0, '127.0.0.1');
    const response = await fetch((await app.getUrl()) + '/v3/api-docs');
    expect(response.status).toBe(200);
    const doc = (await response.json()) as OpenAPIObject;
    const base = '/admin-api/system/auth/';
    expect(doc.paths['/v3/api-docs']).toBeUndefined();
    for (const route of registeredRoutes().filter((r) => r.path.startsWith(base))) {
      expect(doc.paths[route.path]).toHaveProperty(route.method.toLowerCase());
    }
    const login = doc.paths[base + 'login'].post;
    expect(login?.security).toBeUndefined();
    expect(login?.parameters).toContainEqual(expect.objectContaining({ name: 'tenant-id', in: 'header', required: true }));
    expect(login?.requestBody).toMatchObject({ content: { 'application/json': { schema: { $ref: '#/components/schemas/AuthLoginReqVO' } } } });
    expect(doc.components?.schemas?.AuthLoginReqVO).toMatchObject({ required: ['username', 'password'] });
    expect(doc.paths[base + 'refresh-token'].post?.parameters).toContainEqual(
      expect.objectContaining({ name: 'refreshToken', in: 'query', required: true }),
    );
    expect(doc.paths[base + 'get-permission-info'].get?.security).toEqual([{ bearerAuth: [] }]);
  } finally {
    await app.close();
  }
}, 30_000);
