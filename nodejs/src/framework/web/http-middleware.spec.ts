import { createServer, type Server } from 'node:http';
import { connect, type AddressInfo } from 'node:net';

import express, { type Request, type Response } from 'express';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { FORM_MAX_POST_SIZE } from './binding/params.js';
import { rawBodyMiddleware } from './http-middleware.js';

/** 只发请求头与正文开头一段，读到服务端关闭连接为止（test_auth_regressions.raw_post）。 */
function rawPost(port: number, headers: string[], prefix: string, contentLength: number, waitMs = 5_000): Promise<string> {
  return new Promise((resolve, reject) => {
    const socket = connect(port, '127.0.0.1');
    const chunks: Buffer[] = [];
    socket.setTimeout(waitMs, () => {
      socket.destroy();
      reject(new Error('服务端没有响应'));
    });
    socket.on('data', (chunk: Buffer) => chunks.push(chunk));
    socket.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    socket.on('error', reject);
    const head = ['POST /probe HTTP/1.1', 'Host: localhost', `Content-Length: ${contentLength}`, ...headers];
    socket.write(`${head.join('\r\n')}\r\n\r\n${prefix}`);
  });
}

describe('rawBodyMiddleware', () => {
  let server: Server;
  let port: number;

  beforeAll(async () => {
    const app = express();
    app.use(rawBodyMiddleware());
    app.post('/probe', (_request: Request, response: Response) => {
      response.json({ reached: true });
    });
    server = createServer(app);
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    port = (server.address() as AddressInfo).port;
  });

  afterAll(async () => {
    await new Promise<void>((resolve) => server.close(() => resolve()));
  });

  it('POST 表单声明的长度超过 maxPostSize：不等正文，响应后关闭连接（Tomcat parseParameters + maxSwallowSize）', async () => {
    const out = await rawPost(port, ['Content-Type: application/x-www-form-urlencoded'], 'token=x&pad=', FORM_MAX_POST_SIZE + 1);
    expect(out.startsWith('HTTP/1.1 200')).toBe(true);
    expect(out).toMatch(/\r\nConnection: close\r\n/i);
    expect(out.endsWith('{"reached":true}')).toBe(true);
  });

  it('恰好 maxPostSize 的表单与超长 JSON 仍等正文读完', async () => {
    const pending = (['application/x-www-form-urlencoded', 'application/json'] as const).map((contentType) => {
      const length = contentType === 'application/json' ? FORM_MAX_POST_SIZE + 1 : FORM_MAX_POST_SIZE;
      return expect(rawPost(port, [`Content-Type: ${contentType}`], 'x', length, 1_500)).rejects.toThrow('服务端没有响应');
    });
    await Promise.all(pending);
  }, 15_000);
});
