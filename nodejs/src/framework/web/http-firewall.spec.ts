import { describe, expect, it } from 'vitest';

import { rejectsPath } from './http-firewall.js';

describe('StrictHttpFirewall 与 Tomcat 拒绝的请求路径', () => {
  it('规范路径与按段编码的文件名放行', () => {
    for (const path of [
      '/admin-api/infra/file/1/get/a.png',
      '/admin-api/infra/file/1/get/e2e/20261221/%E4%B8%AD%20%23.png',
      '/admin-api/infra/file/1/get/a..b/x.png',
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
    ]) {
      expect(rejectsPath(path), path).toBe(true);
    }
  });
});
