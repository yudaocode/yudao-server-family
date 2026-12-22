import type { INestApplication } from '@nestjs/common';
import { DocumentBuilder, SwaggerModule } from '@nestjs/swagger';
import type { Express } from 'express';

import { WEBSOCKET_PATH } from '../websocket/websocket-hub.js';
import { RESPONSE_SCHEMAS } from './openapi-responses.generated.js';

/** 只挂 JSON 文档。与握手一样，经过全局中间件，免登录且不校验租户。 */
export function registerOpenAPI(app: INestApplication, server: Express, websocket: boolean): void {
  const config = new DocumentBuilder()
    .setTitle('芋道 System & Infra')
    .setVersion('1.0')
    .addSecurity('bearerAuth', { type: 'http', scheme: 'bearer' })
    .addBasicAuth()
    .addApiKey({ type: 'apiKey', in: 'query', name: 'client_id' }, 'clientId')
    .addApiKey({ type: 'apiKey', in: 'query', name: 'client_secret' }, 'clientSecret')
    .build();
  // 标签取接口声明里的模块名（route.ts），不再按控制器类名另加一个
  const document = SwaggerModule.createDocument(app, config, { autoTagControllers: false });
  document.components = { ...document.components, schemas: { ...RESPONSE_SCHEMAS, ...document.components?.schemas } };
  // WebSocket 在 Express 层处理握手，不属于 Nest 控制器。
  if (websocket) {
    document.paths[WEBSOCKET_PATH] = {
      get: {
        summary: 'WebSocket 握手',
        security: [{ bearerAuth: [] }],
        parameters: ['clientId', 'token'].map((name) => ({ name, in: 'query', schema: { type: 'string' } })),
        responses: { '101': { description: '切换到 WebSocket 协议' } },
      },
    };
  }
  const json = JSON.stringify(document);
  server.get('/v3/api-docs', (_request, response) => response.type('application/json').send(json));
}
