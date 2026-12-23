import { once } from 'node:events';
import { request as httpRequest, type IncomingMessage } from 'node:http';
import type { AddressInfo } from 'node:net';

import express from 'express';
import { describe, expect, it } from 'vitest';

import { httpFirewallMiddleware, rejectsPath } from './http-firewall.js';

describe('StrictHttpFirewall 与 Tomcat 拒绝的请求路径', () => {
  it('规范路径与按段编码的文件名放行', () => {
    for (const path of [
      '/admin-api/infra/file/1/get/a.png',
      '/admin-api/infra/file/1/get/e2e/20261221/%E4%B8%AD%20%23.png',
      '/admin-api/infra/file/1/get/a..b/x.png',
      '/admin-api/infra/file/1/get/a%E2%80%A7%C2%85%F0%9F%98%80.png',
      '/admin-api/infra/file/1/get/.hidden',
      '/admin-api/infra/file/1/get',
      '/admin-api/infra/file/1/get/',
      '/',
    ]) {
      expect(rejectsPath(path), path).toBe(false);
    }
  });

  it('非规范路径、编码斜杠与其它禁用写法返回 400', () => {
    for (const path of [
      '/admin-api/infra/file/1/get/a/./x.png',
      '/admin-api/infra/file/1/get/a/../x.png',
      '/admin-api/infra/file/1/get/..%2Fx.png',
      '/admin-api/infra/file/1/get/..%2fx.png',
      '/admin-api/infra/file/1/get//x.png',
      '/admin-api/infra/file/1/get/a/.',
      '/admin-api/infra/file/1/get/a/..',
      '/admin-api/infra/file/1/get/a;b.png',
      '/admin-api/infra/file/1/get/a%3Bb.png',
      '/admin-api/infra/file/1/get/%2E%2E/x.png',
      '/admin-api/infra/file/1/get/a%25b.png',
      '/admin-api/infra/file/1/get/a%5Cb.png',
      '/admin-api/infra/file/1/get/a\\b.png',
      '/admin-api/infra/file/1/get/a%00.png',
      '/admin-api/infra/file/1/get/a%0A.png',
      '/admin-api/infra/file/1/get/a%0d.png',
      '/admin-api/infra/file/1/get/中.png',
      '/admin-api/infra/file/1/get/a\tb.png',
      '/admin-api/infra/file/1/get/a%E2%80%A8.png',
      '/admin-api/infra/file/1/get/a%e2%80%a9.png',
      '/admin-api/infra/file/1/get/a%.png',
      '/admin-api/infra/file/1/get/a%zz.png',
      '/admin-api/infra/file/1/get/a%80.png',
      '/admin-api/infra/file/1/get/a%C0%AE.png',
      '/admin-api/infra/file/1/get/a%ED%A0%80.png',
    ]) {
      expect(rejectsPath(path), path).toBe(true);
    }
  });

  it('真实 HTTP：标准方法放行，其它方法与被拒绝的路径返回 400、空响应体，查询串只检查未编码的字符', async () => {
    const app = express();
    app.use(httpFirewallMiddleware());
    app.use((_request, response) => void response.status(200).send('ok'));
    const server = app.listen(0, '127.0.0.1');
    await once(server, 'listening');
    const { port } = server.address() as AddressInfo;
    const send = async (method: string, path: string): Promise<[number | undefined, string]> => {
      const outgoing = httpRequest({ host: '127.0.0.1', port, method, path, agent: false }).end();
      const [response] = (await once(outgoing, 'response')) as [IncomingMessage];
      let body = '';
      for await (const chunk of response) {
        body += String(chunk);
      }
      return [response.statusCode, body];
    };
    try {
      for (const method of ['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'OPTIONS']) {
        expect(await send(method, '/a'), method).toEqual([200, 'ok']);
      }
      expect(await send('HEAD', '/a')).toEqual([200, '']);
      for (const method of ['TRACE', 'PROPFIND', 'LOCK', 'SEARCH']) {
        expect(await send(method, '/a'), method).toEqual([400, '']);
      }
      expect(await send('GET', '/a%e2%80%a8')).toEqual([400, '']);
      expect(await send('GET', '/a%zz')).toEqual([400, '']);
      expect(await send('GET', '/a?q=%e2%80%a8;//')).toEqual([200, 'ok']);
      for (const char of ['"', '#', '<', '>', '[', '\\', ']', '^', '`', '{', '|', '}']) {
        expect(await send('GET', `/a${char}b`), char).toEqual([400, '']);
        expect(await send('GET', `/a?q=${char}`), char).toEqual([400, '']);
        expect(await send('GET', `/a?q=${encodeURIComponent(char)}`), char).toEqual([200, 'ok']);
      }
    } finally {
      server.close();
    }
  });
});
