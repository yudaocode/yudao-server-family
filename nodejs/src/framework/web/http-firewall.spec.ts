import { once } from 'node:events';
import { request as httpRequest, type IncomingMessage, type OutgoingHttpHeaders } from 'node:http';
import { connect, type AddressInfo } from 'node:net';

import express from 'express';
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest';

import type { ApiLogDispatcher } from '../apilog/dispatcher.js';
import type { SecurityBackend } from '../security/security-backend.js';
import { apiLogMiddleware } from './api-log.js';
import { installConnector, originFormOf, rejectedByConnector, rejectedByFirewall } from './http-firewall.js';
import { authenticateMiddleware, corsMiddleware, rawBodyMiddleware } from './http-middleware.js';

const FILE = '/admin-api/infra/file/1/get/';

describe('请求地址的检查', () => {
  it('规范路径与按段编码的文件名放行', () => {
    for (const url of [
      ...['a.png', 'e2e/20261221/%E4%B8%AD%20%23.png', 'a..b/x.png', 'a%E2%80%A7%C2%85%F0%9F%98%80.png', '.hidden', ''].map((name) => FILE + name),
      '/',
      '/a?q=%e2%80%a8;//%2f%25%zz',
      '/a?ids%5B%5D=1',
    ]) {
      expect([rejectedByConnector(url), rejectedByFirewall(url)], url).toEqual([false, false]);
    }
  });

  it('Tomcat 连接器拒绝', () => {
    for (const name of ['..%2Fx', '..%2fx', 'a%5Cb', 'a\\b', 'a%00', '中', 'a\tb', 'a%', 'a%zz', 'a%80', 'a%C0%AE', 'a%ED%A0%80']) {
      expect(rejectedByConnector(FILE + name), name).toBe(true);
    }
    for (const char of ['"', '#', '<', '>', '[', '\\', ']', '^', '`', '{', '|', '}', 'ä']) {
      expect(rejectedByConnector(`/a${char}b`), char).toBe(true);
      expect(rejectedByConnector(`/a?q=${char}`), char).toBe(true);
      expect(rejectedByConnector(`/a?q=${encodeURIComponent(char)}`), char).toBe(false);
    }
  });

  it('越过根目录、不以 / 开头由 Tomcat 连接器拒绝', () => {
    for (const url of [
      ...['/..', '/../x', '/%2e%2e/x', '/p/../../x', '/p/%2e%2e/%2E%2E/x', '/p/..;a/../../x', '/p/../..', '/p/a/../../../x'],
      ...['//../x', '/./../x', '/;a/../x', '/..;a/x', '/p;a/../../x', '*', 'p/ab'],
    ]) {
      expect(rejectedByConnector(url), url).toBe(true);
    }
    for (const url of ['/p/a/../../x', '/p/..', '/p;a/../x', '/.', '//', '/;', '/p/%252e']) {
      expect([rejectedByConnector(url), rejectedByFirewall(url)], url).toEqual([false, true]);
    }
    for (const url of ['/...', '/..x']) {
      expect([rejectedByConnector(url), rejectedByFirewall(url)], url).toEqual([false, false]);
    }
  });

  it('路径参数里的编码不由 Tomcat 检查，留给 StrictHttpFirewall；未编码的字符仍由 Tomcat 拒绝', () => {
    for (const url of ['/p/a;%zz', '/p/a;%2F', '/p/a;%80', '/p/a;%00/b']) {
      expect([rejectedByConnector(url), rejectedByFirewall(url)], url).toEqual([false, true]);
    }
    for (const url of ['/p/a;{b}', '/p/a;b/%zz']) {
      expect(rejectedByConnector(url), url).toBe(true);
    }
  });

  it('StrictHttpFirewall 拒绝', () => {
    const names = ['a/./x', 'a/../x', '/x', 'a/.', 'a/..', 'a;b', 'a%3Bb', '%2E%2E/x', 'a%25b', 'a%0A', 'a%0d', 'a%E2%80%A8', 'a%e2%80%a9'];
    for (const name of names) {
      expect([rejectedByConnector(FILE + name), rejectedByFirewall(FILE + name)], name).toEqual([false, true]);
    }
  });
});

describe('绝对形式的请求目标（Tomcat 10.1.55 实跑）', () => {
  const of = (url: string, host?: string, httpVersion = '1.1') =>
    originFormOf({ url, httpVersion, headersDistinct: host === undefined ? {} : { host: [host] } } as unknown as IncomingMessage);

  it('去掉协议、用户信息与主机，没有路径时为 /', () => {
    for (const [url, want] of [
      ['http://localhost/p/ab', '/p/ab'],
      ['http://localhost/p/ab?q=1&b=http://x/', '/p/ab?q=1&b=http://x/'],
      ['http://localhost', '/'],
      ['http://localhost?q=/a/b', '/?q=/a/b'],
      ['hTTps://LOCALHOST/p/ab', '/p/ab'],
      ['http://user:p%zz@localhost/p/a@b', '/p/a@b'],
      ['http://@localhost//p/../ab', '//p/../ab'],
    ] as const) {
      expect(of(url, 'localhost'), url).toBe(want);
    }
    expect(of('http://[::1]:80/p', '[::1]:80')).toBe('/p');
    expect(of('http://localhost/p', 'LOCALHOST')).toBe('/p');
  });

  it('主机或端口与 Host 头不一致时拒绝，HTTP/1.0 不比较', () => {
    for (const [url, host] of [
      ['http://other/p', 'localhost'],
      ['http://localhost:80/p', 'localhost'],
      ['http://localhost/p', 'localhost:80'],
      ['http://localhost/p', ''],
      ['http:///p', 'localhost'],
      ['http://localhost;a=b/p', 'localhost'],
      ['http://a{b@localhost/p', 'localhost'],
    ] as const) {
      expect(of(url, host), url).toBeNull();
    }
    expect(of('http://other/p', 'localhost', '1.0')).toBe('/p');
    expect(of('http://other/p', undefined, '1.0')).toBe('/p');
  });

  it('主机按 Tomcat 的规则检查：绝对形式与普通路径的 Host 头、HTTP/1.0 都一样', () => {
    const all = (host: string) => [
      ...[of(`http://${host}/p`, host), of(`http://${host}/p`, undefined, '1.0')],
      ...[of('/p', host), of('/p', host, '1.0')],
    ];
    for (const host of [
      ...['', 'localhost', 'yudao-server:48080', 'admin.example.com', '192.168.1.10:48080', '[fe80::1]:48080'],
      ...['localhost:', 'localhost:99999', 'localhost:002147483647', 'a.', 'a--b.c-1', '999.1.1.1', 'xn--a', '[::1]:', '[::ffff:1.2.3.4]'],
    ]) {
      expect(all(host), host).toEqual(['/p', '/p', '/p', '/p']);
    }
    for (const host of [
      ...['yudao_server:48080', 'localhost:8a', 'localhost:2147483648', 'localhost:-1', 'localhost, other', ':80', '*'],
      ...['a_b', '-a', 'a-.b', 'a..b', 'xn--', 'a%41', 'a!b', '[::1', '[::g]', '[::1]x', '[1::2::3]', '[fe80::1%en0]'],
    ]) {
      expect(all(host), host).toEqual([null, null, null, null]);
    }
    // 缺右方括号的 IPv6：Tomcat 读 IPv4 尾段时遇到冒号或超过 255 的数就停下，不再要求右方括号
    for (const host of [
      ...['[::1.2.3.4:', '[::ffff:1.2.3.4:', '[1:2:3:4:5::1.2.3.4:', '[1:2:3:4:5:6:1.2.3.4:', '[::1.2.3:', '[::1.2.3.:', '[::1.2.3.4.5:80'],
      ...['[::1.2.3:80', '[::1.2.3:2147483647', '[::1.2.3.256', '[::1.2.3.256.a-b.com:80', '[::256.1', '[::1234.com', '[::0.1:'],
    ]) {
      expect(all(host), host).toEqual(['/p', '/p', '/p', '/p']);
    }
    for (const host of [
      ...['[::1.2.3.4', '[::1.2.3.4:80', '[::1.2.3.4::', '[::1.2.3.4:a', '[::1.2.3', '[::1.2.3:8a', '[::1.2.3:2147483648', '[::1.2.3-a:'],
      ...['[::01.2.3.4:', '[::1.02:', '[::a.2.3.4:', '[1.2.3.4:', '[::1:', '[::.1:', '[1:2:3:4:1.2.3.4:', '[1:2:3:4:5:6::1.2.3.4:', '[1::2::1.2.3.4:'],
      ...['[::12345.com', '[::999g.1', '[::1.2.3.256]', '[::1.2.3.256_'],
      // 含 % 的一律拒绝，net.isIPv6 单独会放行带区域标识的写法
      ...['[::1%en0:1.2.3.4:', '[fe80::1%25en0:1.2.3.256', '[::%1.2.3.4:', '[::1.2.3.4%en0:', '[::1.2.3.256%en0'],
    ]) {
      expect(all(host), host).toEqual([null, null, null, null]);
    }
    // HTTP/1.0 可以没有 Host 头；绝对形式以请求目标里的主机为准
    expect([of('/p', undefined, '1.0'), of('http://localhost/p', 'a_b', '1.0')]).toEqual(['/p', '/p']);
  });

  it('其它写法原样返回，由连接器的检查拒绝', () => {
    for (const url of ['http:/p', 'httpx://localhost/p', 'ws://localhost/p', 'ftp://localhost/p', '*']) {
      expect(of(url, 'localhost'), url).toBe(url);
      expect(rejectedByConnector(url), url).toBe(true);
    }
    expect(of('/p?u=http://other/', 'localhost')).toBe('/p?u=http://other/');
  });
});

describe('被拒请求的响应与访问日志（Java 9be291b8 完整服务实跑）', () => {
  const PAGE = '/admin-api/system/user/page';
  const ORIGIN = 'http://admin.example.com';
  const UNAUTHORIZED = { code: 401, msg: '账号未登录', data: null };
  const VARY = 'Origin, Access-Control-Request-Method, Access-Control-Request-Headers';
  const app = express();
  const logs: Array<Record<string, unknown>> = [];
  let checks = 0;
  let server: ReturnType<typeof app.listen>;

  beforeAll(async () => {
    const dispatcher = { submitAccess: (row: Record<string, unknown>) => logs.push(row) } as unknown as ApiLogDispatcher;
    const backend = { checkAccessToken: () => Promise.reject(new Error(`不应校验令牌 ${++checks}`)) } as unknown as SecurityBackend;
    app.use(corsMiddleware());
    app.use(apiLogMiddleware({ dispatcher, accessLogEnable: true }));
    app.use(rawBodyMiddleware());
    app.use(authenticateMiddleware(backend));
    app.use((_request, response) => void response.status(200).send('ok'));
    server = app.listen(0, '127.0.0.1');
    installConnector(server, app);
    await once(server, 'listening');
  });

  beforeEach(() => {
    logs.length = 0;
  });

  afterAll(() => {
    server.close();
  });

  const send = async (method: string, path: string, headers: OutgoingHttpHeaders | string[] = {}) => {
    const { port } = server.address() as AddressInfo;
    const outgoing = httpRequest({ host: '127.0.0.1', port, method, path, headers, agent: false }).end();
    const [response] = (await once(outgoing, 'response')) as [IncomingMessage];
    let body = '';
    for await (const chunk of response) {
      body += String(chunk);
    }
    return { status: response.statusCode, headers: response.headers, body };
  };

  it('标准方法放行，没有 Origin 时也带 Vary', async () => {
    for (const method of ['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'OPTIONS']) {
      const got = await send(method, PAGE);
      expect([got.status, got.body, got.headers.vary], method).toEqual([200, 'ok', VARY]);
    }
    expect(await send('HEAD', PAGE)).toMatchObject({ status: 200, body: '' });
  });

  it('连接器拒绝：响应体为空，没有 CORS 头，不写访问日志，预检也一样', async () => {
    for (const path of [
      ...['%2F', '%5C', '%00', '%80', '%zz', '{b}', '?q={', '?ids[]=1'].map((suffix) => PAGE + suffix),
      ...['/../x', '/a/%2e%2e/..;b/x'],
    ]) {
      for (const method of ['GET', 'OPTIONS']) {
        const got = await send(method, path, { origin: ORIGIN, 'access-control-request-method': 'GET' });
        expect([got.status, got.body, got.headers.vary, got.headers['access-control-allow-origin']], path).toEqual([400, '', undefined, undefined]);
      }
    }
    const trace = await send('TRACE', PAGE, { origin: ORIGIN });
    expect([trace.status, trace.body, trace.headers.allow, trace.headers.vary]).toEqual([400, '', 'HEAD, DELETE, POST, GET, OPTIONS, PUT', undefined]);
    expect(logs).toEqual([]);
  });

  it('OPTIONS * 返回 200 与 Allow，没有 CORS 头，不写访问日志；其它方法的 * 拒绝', async () => {
    const got = await send('OPTIONS', '*', { origin: ORIGIN, 'access-control-request-method': 'GET' });
    expect([got.status, got.body, got.headers.allow, got.headers.vary]).toEqual([200, '', 'GET, HEAD, POST, PUT, DELETE, OPTIONS', undefined]);
    const rejected = await send('GET', '*', { origin: ORIGIN });
    expect([rejected.status, rejected.body, rejected.headers.allow, rejected.headers.vary]).toEqual([400, '', undefined, undefined]);
    expect(logs).toEqual([]);
  });

  it('Host 头不合法或重复：由连接器拒绝，没有 CORS 头，不写访问日志；合法的主机、端口与 IPv6 照常处理', async () => {
    for (const host of ['admin.example.com', 'yudao-server:48080', '10.0.0.8:48080', '[::1]:48080', '[::1.2.3.4:']) {
      const got = await send('GET', PAGE, { host });
      expect([got.status, got.body], host).toEqual([200, 'ok']);
    }
    await expect.poll(() => logs.length).toBe(5);
    for (const hosts of [['yudao_server'], ['localhost:8a'], ['[::g]'], ['localhost', 'localhost'], ['localhost', 'other']]) {
      // 对象写法不能发重复的 Host 头，改传原始头数组
      const raw = hosts.flatMap((host) => ['Host', host]);
      for (const method of ['GET', 'POST', 'OPTIONS', 'TRACE', 'PROPFIND']) {
        const got = await send(method, PAGE, [...raw, 'Origin', ORIGIN, 'Access-Control-Request-Method', 'GET']);
        expect([got.status, got.body, got.headers.vary, got.headers.allow], `${method} ${String(hosts)}`).toEqual([400, '', undefined, undefined]);
      }
      const asterisk = await send('OPTIONS', '*', raw);
      expect([asterisk.status, asterisk.headers.allow], String(hosts)).toEqual([400, 'GET, HEAD, POST, PUT, DELETE, OPTIONS']);
    }
    // 代理转发头不影响 Host 的检查
    expect((await send('GET', '/x', { 'x-forwarded-host': 'a_b' })).status).toBe(200);
    expect(logs).toHaveLength(5);
  });

  it('绝对形式的请求目标：与普通路径走同一条链，访问日志记路径；主机与 Host 头不一致时拒绝', async () => {
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    const passed = await send('GET', `${base}${PAGE}?a=1`, { origin: ORIGIN });
    expect([passed.status, passed.body, passed.headers['access-control-allow-origin']]).toEqual([200, 'ok', ORIGIN]);
    const rejected = await send('GET', `${base}/admin-api/system/./user/page`, { origin: ORIGIN });
    expect([rejected.status, JSON.parse(rejected.body)]).toEqual([400, UNAUTHORIZED]);
    await expect.poll(() => logs.length).toBe(2);
    expect(logs.map((log) => log.requestUrl)).toEqual([PAGE, '/admin-api/system/./user/page']);
    for (const target of [`http://other.example.com${PAGE}`, `${base}/../x`, `${base}/a%2Fb`]) {
      const got = await send('GET', target, { origin: ORIGIN });
      expect([got.status, got.body, got.headers.vary], target).toEqual([400, '', undefined]);
    }
  });

  it('绝对形式里 Express 解析不了的用户信息与主机：合法的照常处理，不合法的返回 400，都不是 404', async () => {
    const host = `127.0.0.1:${(server.address() as AddressInfo).port}`;
    for (const [target, hostHeader] of [
      [`http://us%zzer@${host}`, host],
      [`http://%80:%4@${host}`, host],
      ['http://xn--a', 'xn--a'],
    ] as const) {
      const passed = await send('GET', `${target}${PAGE}?a=1`, { origin: ORIGIN, host: hostHeader });
      expect([passed.status, passed.body, passed.headers['access-control-allow-origin']], target).toEqual([200, 'ok', ORIGIN]);
      const rejected = await send('GET', `${target}/admin-api/a/./b`, { origin: ORIGIN, host: hostHeader });
      expect([rejected.status, JSON.parse(rejected.body)], target).toEqual([400, UNAUTHORIZED]);
    }
    await expect.poll(() => logs.length).toBe(6);
    expect(new Set(logs.map((log) => log.requestUrl))).toEqual(new Set([PAGE, '/admin-api/a/./b']));
    for (const [target, hostHeader] of [
      [`http://us%zzer@other.example.com${PAGE}`, host],
      [`http://us%zzer@${host}/../x`, host],
      [`http://us%zzer@${host}/a%2Fb`, host],
      [`http://xn--${PAGE}`, 'xn--'],
      [`http://[::1${PAGE}`, '[::1'],
      [`http://[::1]x${PAGE}`, '[::1]x'],
    ] as const) {
      const got = await send('GET', target, { origin: ORIGIN, host: hostHeader });
      expect([got.status, got.body, got.headers.vary], target).toEqual([400, '', undefined]);
    }
    const trace = await send('TRACE', `http://us%zzer@${host}${PAGE}`);
    expect([trace.status, trace.headers.allow]).toEqual([400, 'HEAD, DELETE, POST, GET, OPTIONS, PUT']);
    expect(logs).toHaveLength(6);
  });

  it('查询串里未编码的非 ASCII 字节同样拒绝', async () => {
    const socket = connect((server.address() as AddressInfo).port, '127.0.0.1');
    socket.write(Buffer.from(`GET ${PAGE}?q=\u00e4\u00b8\u00ad HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n`, 'latin1'));
    const [chunk] = (await once(socket, 'data')) as [Buffer];
    socket.destroy();
    expect(chunk.toString('latin1')).toMatch(/^HTTP\/1\.1 400 /);
  });

  it('防火墙拒绝路径：HTTP 400、未登录的 JSON，带 CORS 头，不校验令牌', async () => {
    for (const path of [
      ...['/admin-api/system/./user/page', '/admin-api//system/user/page'],
      ...[';a=b', ';%zz', '/..', '%2e', '%25', '%E2%80%A8'].map((suffix) => PAGE + suffix),
    ]) {
      const got = await send('GET', path, { origin: ORIGIN, authorization: 'Bearer x', 'tenant-id': '7' });
      expect([got.status, JSON.parse(got.body), got.headers['content-type']], path).toEqual([400, UNAUTHORIZED, 'application/json; charset=utf-8']);
      expect([got.headers.vary, got.headers['access-control-allow-origin'], got.headers['access-control-allow-credentials']]).toEqual([VARY, ORIGIN, 'true']);
    }
    expect((await send('GET', '/x/./y')).status).toBe(400);
    expect(checks).toBe(0);
  });

  it('防火墙拒绝非标准方法：响应体为空，带 CORS 头', async () => {
    for (const method of ['PROPFIND', 'LOCK', 'SEARCH']) {
      const got = await send(method, PAGE, { origin: ORIGIN });
      expect([got.status, got.body, got.headers['access-control-allow-origin']], method).toEqual([400, '', ORIGIN]);
    }
  });

  it('路径会被防火墙拒绝的预检请求由 CORS 返回 200', async () => {
    const got = await send('OPTIONS', '/admin-api/system/./user/page', { origin: ORIGIN, 'access-control-request-method': 'GET' });
    expect([got.status, got.body, got.headers['access-control-allow-methods']]).toEqual([200, '', 'GET']);
  });

  it('防火墙拒绝的请求写访问日志：结果码 0、没有用户，租户取请求头（按 ApiAccessLogFilter 源码）', async () => {
    await send('GET', '/admin-api/system/./user/page?a=1', { 'tenant-id': '7' });
    await expect.poll(() => logs.length).toBe(1);
    expect(logs[0]).toMatchObject({ requestUrl: '/admin-api/system/./user/page', resultCode: 0, resultMsg: '', userId: 0n, tenantId: 7n, operateModule: null });
  });
});
