/**
 * 示例模块（demo01 联系人、demo02 分类树、demo03 学生 normal/erp/inner）的真库加真 HTTP 集成：起完整应用（同 src/main.ts 的装配），
 * 用管理员令牌与无权限用户的令牌发请求，核对响应、错误码、校验文案、导出的 xlsx、访问日志与库表的审计列、逻辑删除。
 * 数据现场写入，名称带随机后缀；种子里的示例数据不动。
 */
import 'reflect-metadata';

import type { AddressInfo } from 'node:net';

import { NestFactory } from '@nestjs/core';
import { ExpressAdapter, type NestExpressApplication } from '@nestjs/platform-express';
import ExcelJS from 'exceljs';
import express from 'express';
import type { DataSource } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { AppModule } from '../../src/app.module.js';
import { ApiLogDispatcher } from '../../src/framework/apilog/dispatcher.js';
import { CaptchaEngine } from '../../src/framework/captcha/captcha-engine.js';
import { configureLogger } from '../../src/framework/config/logger.js';
import { DEFAULT_ENCRYPTOR_PASSWORD, Encryptor } from '../../src/framework/db/encryptor.js';
import { RedisCaptchaStore } from '../../src/framework/redis/captcha-store.js';
import { apiLogMiddleware } from '../../src/framework/web/api-log.js';
import { installConnector } from '../../src/framework/web/http-firewall.js';
import { authenticateMiddleware, corsMiddleware, rawBodyMiddleware } from '../../src/framework/web/http-middleware.js';
import { SystemSecurityBackend } from '../../src/system/security/system-security.backend.js';
import { defaultSmsCodeConfig } from '../../src/system/sms/code/sms-code.config.js';
import { bitSql, clock, connect, createUser, disconnect, exec, isPostgres, isSqlServer, suffix } from './support.js';

type Resources = Awaited<ReturnType<typeof connect>>;

interface Reply {
  readonly status: number;
  readonly headers: Headers;
  readonly bytes: Buffer;
}

interface Result {
  code: number;
  msg: string;
  data: any; // eslint-disable-line @typescript-eslint/no-explicit-any
}

let resources: Resources;
let db: DataSource;
let app: NestExpressApplication;
let baseUrl: string;
let adminToken: string;
let guestToken: string;

const TENANT = '1';

/** 本地时间文本（Asia/Shanghai）对应的时间戳，LocalDateTime 在 JSON 里是毫秒时间戳。 */
function ms(text: string): number {
  return Date.parse(`${text.replace(' ', 'T')}+08:00`);
}

async function send(
  method: string,
  path: string,
  options: { token?: string | null; query?: Record<string, string | number>; body?: unknown } = {},
): Promise<Reply> {
  const url = new URL(`/admin-api${path}`, baseUrl);
  for (const [key, value] of Object.entries(options.query ?? {})) {
    url.searchParams.set(key, String(value));
  }
  const headers: Record<string, string> = { 'tenant-id': TENANT };
  if (options.token !== null) {
    headers.authorization = `Bearer ${options.token ?? adminToken}`;
  }
  let body: string | undefined;
  if (options.body !== undefined) {
    headers['content-type'] = 'application/json';
    body = JSON.stringify(options.body);
  }
  const response = await fetch(url, { method, headers, body });
  return { status: response.status, headers: response.headers, bytes: Buffer.from(await response.arrayBuffer()) };
}

async function call(
  method: string,
  path: string,
  options: { token?: string | null; query?: Record<string, string | number>; body?: unknown } = {},
): Promise<Result> {
  const reply = await send(method, path, options);
  return JSON.parse(reply.bytes.toString('utf8')) as Result;
}

async function login(username: string, password: string): Promise<string> {
  const result = await call('POST', '/system/auth/login', { token: null, body: { username, password } });
  expect(result.code, JSON.stringify(result)).toBe(0);
  return result.data.accessToken as string;
}

/** 查询结果的每个值统一成文本（MySQL 与 PostgreSQL 的 bigint、smallint 返回类型不同），NULL 仍为 null。 */
async function rows(sql: string, parameters: unknown[]): Promise<Array<Record<string, string | null>>> {
  const found = await exec<Array<Record<string, unknown>>>(db, sql, parameters);
  return found.map((line) => Object.fromEntries(Object.entries(line).map(([key, value]) => [key, value === null ? null : String(value)])));
}

async function row(sql: string, parameters: unknown[]): Promise<Record<string, string | null>> {
  return (await rows(sql, parameters))[0] ?? {};
}

/** 审计列、租户与逻辑删除状态（deleted 取成整数文本）。 */
async function audit(table: string, id: number | bigint): Promise<Record<string, string>> {
  const found = await row(
    `SELECT creator, updater, tenant_id, ${bitSql('deleted')} AS deleted, create_time, update_time FROM ${table} WHERE id = ?`,
    [String(id)],
  );
  return Object.fromEntries(Object.entries(found).map(([key, value]) => [key, value === null ? 'NULL' : String(value)]));
}

function expectRecent(text: string | undefined): void {
  const at = ms(text ?? '');
  expect(Math.abs(Date.now() - at), `时间 ${text}`).toBeLessThan(60_000);
}

async function sheetOf(reply: Reply): Promise<string[][]> {
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.load(reply.bytes as unknown as ArrayBuffer);
  expect(workbook.worksheets.map((sheet) => sheet.name)).toEqual(['数据']);
  const sheet = workbook.worksheets[0];
  const result: string[][] = [];
  sheet?.eachRow((excelRow) => {
    const cells: string[] = [];
    for (let i = 1; i <= excelRow.cellCount; i++) {
      const cell = excelRow.getCell(i);
      // 日期单元格（同 EasyExcel 写成日期数值 + 格式）：ExcelJS 读成 UTC 墙钟的 Date，按单元格格式还原展示文本
      if (cell.value instanceof Date) {
        // 默认格式与 ExcelWriter 一致，ExcelJS 读回时去除分隔符的转义。
        expect(cell.numFmt).toBe('yyyy-mm-dd hh:mm:ss');
        cells.push(cell.value.toISOString().slice(0, 19).replace('T', ' '));
      } else {
        cells.push(cell.text);
      }
    }
    result.push(cells);
  });
  return result;
}

function expectAttachment(reply: Reply, fileName: string): void {
  expect(reply.status).toBe(200);
  expect(reply.headers.get('content-disposition')).toBe(`attachment;filename=${encodeURIComponent(fileName)}`);
  expect(reply.headers.get('content-type')).toContain('application/vnd.ms-excel');
  // xlsx 是 zip 包
  expect(reply.bytes.subarray(0, 2).toString('latin1')).toBe('PK');
}

function sleep(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

/** 访问日志是异步写入的：等到比 sinceId 新的一条。 */
async function accessLogAfter(sinceId: number, url: string): Promise<Record<string, string | number | null>> {
  for (let attempt = 0; attempt < 60; attempt++) {
    const found = await rows(
      'SELECT id, result_code, result_msg, operate_module, operate_name, operate_type, user_id, request_method FROM infra_api_access_log WHERE id > ? AND request_url = ? ORDER BY id DESC',
      [sinceId, url],
    );
    const [first] = found;
    if (first !== undefined) {
      return { ...first, result_code: Number(first.result_code), operate_type: Number(first.operate_type), user_id: Number(first.user_id) };
    }
    await sleep(250);
  }
  throw new Error(`没有等到访问日志 ${url}`);
}

async function maxAccessLogId(): Promise<number> {
  return Number((await row('SELECT COALESCE(MAX(id), 0) AS m FROM infra_api_access_log', [])).m);
}

function pageQuery(query: Record<string, string | number>): Record<string, string | number> {
  return { pageNo: 1, pageSize: 10, ...query };
}

beforeAll(async () => {
  configureLogger('error');
  resources = await connect();
  db = resources.dataSource;
  const { engine } = await CaptchaEngine.create({ type: 'blockPuzzle', waterMark: '' }, new RedisCaptchaStore(resources.redis));
  const server = express();
  server.set('case sensitive routing', true);
  server.set('strict routing', true);
  server.disable('x-powered-by');
  app = await NestFactory.create<NestExpressApplication>(
    AppModule.forRoot({
      dataSource: db,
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
      sse: { enable: false, heartbeatIntervalMs: 25_000, emitterTimeoutMs: 1_800_000, retryIntervalMs: 5000, sendTimeoutMs: 3000, maxSendFailures: 3 },
    }),
    new ExpressAdapter(server),
    { bodyParser: false, logger: false },
  );
  installConnector(app.getHttpServer(), server);
  app.use(corsMiddleware());
  app.use(apiLogMiddleware({ dispatcher: app.get(ApiLogDispatcher), accessLogEnable: true }));
  app.use(rawBodyMiddleware());
  app.use(authenticateMiddleware(app.get(SystemSecurityBackend)));
  await app.listen(0, '127.0.0.1');
  baseUrl = `http://127.0.0.1:${(app.getHttpServer().address() as AddressInfo).port}`;

  adminToken = await login('admin', 'admin123');
  const guest = `guest${suffix()}`;
  await createUser(db, 1n, guest, 'pass1234');
  guestToken = await login(guest, 'pass1234');
});

afterAll(async () => {
  await app?.close();
  await disconnect(resources);
});

const BIRTHDAY = '1990-01-02 03:04:05';

describe('权限与登录', () => {
  const guestCalls: Array<[string, string, Record<string, string | number>?]> = [
    ['GET', '/infra/demo01-contact/page'],
    ['GET', '/infra/demo01-contact/get', { id: 1 }],
    ['GET', '/infra/demo01-contact/export-excel'],
    ['DELETE', '/infra/demo01-contact/delete', { id: 1 }],
    ['DELETE', '/infra/demo01-contact/delete-list', { ids: '1' }],
    ['GET', '/infra/demo02-category/list'],
    ['GET', '/infra/demo02-category/get', { id: 1 }],
    ['GET', '/infra/demo02-category/export-excel'],
    ['DELETE', '/infra/demo02-category/delete', { id: 1 }],
    ['GET', '/infra/demo03-student-normal/page'],
    ['GET', '/infra/demo03-student-normal/export-excel'],
    ['GET', '/infra/demo03-student-normal/demo03-course/list-by-student-id', { studentId: 1 }],
    ['GET', '/infra/demo03-student-normal/demo03-grade/get-by-student-id', { studentId: 1 }],
    ['DELETE', '/infra/demo03-student-normal/delete', { id: 1 }],
    ['GET', '/infra/demo03-student-inner/page'],
    ['GET', '/infra/demo03-student-inner/export-excel'],
    ['DELETE', '/infra/demo03-student-inner/delete-list', { ids: '1' }],
    ['GET', '/infra/demo03-student-erp/page'],
    ['GET', '/infra/demo03-student-erp/export-excel'],
    ['GET', '/infra/demo03-student-erp/demo03-course/page', { studentId: 1 }],
    ['GET', '/infra/demo03-student-erp/demo03-course/get', { id: 1 }],
    ['DELETE', '/infra/demo03-student-erp/demo03-course/delete', { id: 1 }],
    ['DELETE', '/infra/demo03-student-erp/demo03-course/delete-list', { ids: '1' }],
    ['GET', '/infra/demo03-student-erp/demo03-grade/page', { studentId: 1 }],
    ['GET', '/infra/demo03-student-erp/demo03-grade/get', { id: 1 }],
    ['DELETE', '/infra/demo03-student-erp/demo03-grade/delete', { id: 1 }],
    ['DELETE', '/infra/demo03-student-erp/demo03-grade/delete-list', { ids: '1' }],
  ];

  it('没有权限的用户在所有只读与删除接口上得到 403', async () => {
    for (const [method, path, query] of guestCalls) {
      const result = await call(method, path, { token: guestToken, query });
      expect([result.code, result.msg], `${method} ${path}`).toEqual([403, '没有该操作权限']);
    }
  });

  it('没有权限的用户在写接口上得到 403，参数绑定错误先于权限判定', async () => {
    const valid = { name: 'x', sex: 1, birthday: ms(BIRTHDAY), description: 'd' };
    const writes: Array<[string, string, unknown]> = [
      ['POST', '/infra/demo01-contact/create', valid],
      ['PUT', '/infra/demo01-contact/update', { ...valid, id: 1 }],
      ['POST', '/infra/demo02-category/create', { name: 'x', parentId: 0 }],
      ['PUT', '/infra/demo02-category/update', { id: 1, name: 'x', parentId: 0 }],
      ['POST', '/infra/demo03-student-normal/create', { ...valid, demo03Courses: [] }],
      ['PUT', '/infra/demo03-student-inner/update', { ...valid, id: 1, demo03Courses: [] }],
      ['POST', '/infra/demo03-student-erp/create', valid],
      ['POST', '/infra/demo03-student-erp/demo03-course/create', { studentId: 1, name: 'x', score: 1 }],
      ['PUT', '/infra/demo03-student-erp/demo03-grade/update', { id: 1, name: 'x' }],
    ];
    for (const [method, path, body] of writes) {
      const result = await call(method, path, { token: guestToken, body });
      expect([result.code, result.msg], `${method} ${path}`).toEqual([403, '没有该操作权限']);
    }
    const invalid = await call('POST', '/infra/demo01-contact/create', { token: guestToken, body: {} });
    expect([invalid.code, invalid.msg]).toEqual([400, '请求参数不正确:名字不能为空']);
  });

  it('匿名请求得到 401', async () => {
    const result = await call('GET', '/infra/demo01-contact/page', { token: null });
    expect([result.code, result.msg]).toEqual([401, '账号未登录']);
  });
});

describe('demo01 联系人', () => {
  const body = (name: string, extra: Record<string, unknown> = {}) => ({
    name,
    sex: 1,
    birthday: ms(BIRTHDAY),
    description: '简介',
    ...extra,
  });

  it('增改查删：响应字段、审计列、逻辑删除', async () => {
    const name = `联系人-${suffix()}`;
    const created = await call('POST', '/infra/demo01-contact/create', { body: body(name, { avatar: 'http://a/b.png' }) });
    expect(created.code, JSON.stringify(created)).toBe(0);
    const id = created.data as number;
    expect(typeof id).toBe('number');

    const dbRow = await row('SELECT name, sex, birthday, description, avatar FROM yudao_demo01_contact WHERE id = ?', [String(id)]);
    expect(dbRow).toMatchObject({ name, sex: '1', birthday: BIRTHDAY, description: '简介', avatar: 'http://a/b.png' });
    const afterCreate = await audit('yudao_demo01_contact', id);
    expect(afterCreate).toMatchObject({ creator: '1', updater: '1', tenant_id: TENANT, deleted: '0' });
    expectRecent(afterCreate.create_time);

    const got = await call('GET', '/infra/demo01-contact/get', { query: { id } });
    expect(got.code).toBe(0);
    expect(Object.keys(got.data)).toEqual(['id', 'name', 'sex', 'birthday', 'description', 'avatar', 'createTime']);
    expect(got.data).toMatchObject({ id, name, sex: 1, birthday: ms(BIRTHDAY), description: '简介', avatar: 'http://a/b.png' });
    expect(Math.abs((got.data.createTime as number) - Date.now())).toBeLessThan(60_000);

    // 更新：null 字段不改（avatar 保持），其它字段改写
    const updated = await call('PUT', '/infra/demo01-contact/update', { body: body(`${name}-改`, { id, sex: 2, description: '新简介' }) });
    expect([updated.code, updated.data]).toEqual([0, true]);
    const after = await row('SELECT name, sex, description, avatar, creator, updater FROM yudao_demo01_contact WHERE id = ?', [String(id)]);
    expect(after).toMatchObject({ name: `${name}-改`, sex: '2', description: '新简介', avatar: 'http://a/b.png', creator: '1', updater: '1' });

    // 逻辑删除：行还在，deleted=1，查不到
    const deleted = await call('DELETE', '/infra/demo01-contact/delete', { query: { id } });
    expect([deleted.code, deleted.data]).toEqual([0, true]);
    expect(await audit('yudao_demo01_contact', id)).toMatchObject({ deleted: '1', updater: '1', creator: '1', tenant_id: TENANT });
    expect((await call('GET', '/infra/demo01-contact/get', { query: { id } })).data).toBeNull();
    expect(await call('DELETE', '/infra/demo01-contact/delete', { query: { id } })).toMatchObject({ code: 1_001_201_000, msg: '示例联系人不存在' });
    expect(await call('PUT', '/infra/demo01-contact/update', { body: body('x', { id }) })).toMatchObject({
      code: 1_001_201_000,
      msg: '示例联系人不存在',
    });
  });

  it('请求体带的 id 照写（MySQL）、由序列覆盖（PostgreSQL）或被自增列拒绝（SQL Server），update 不带 id 报不存在', async () => {
    const name = `联系人-${suffix()}`;
    const explicit = 700_000_000 + (Number.parseInt(suffix(), 16) % 1_000_000);
    const created = await call('POST', '/infra/demo01-contact/create', { body: body(name, { id: explicit }) });
    expect(await call('PUT', '/infra/demo01-contact/update', { body: body(name) })).toMatchObject({ code: 1_001_201_000 });
    if (isSqlServer()) {
      // 同 Java：自增列不接受显式主键（IDENTITY_INSERT 为 OFF），按系统异常返回、不写入
      expect(created).toMatchObject({ code: 500, msg: '系统异常' });
      const written = await row('SELECT COUNT(*) AS total FROM yudao_demo01_contact WHERE id = ? OR name = ?', [String(explicit), name]);
      expect(Number(written.total)).toBe(0);
      return;
    }
    expect(created.code).toBe(0);
    if (isPostgres()) {
      expect(created.data).not.toBe(explicit);
    } else {
      expect(created.data).toBe(explicit);
    }
    await call('DELETE', '/infra/demo01-contact/delete', { query: { id: created.data as number } });
  });

  it('参数校验文案与 Java VO 一致、一次只报一个错', async () => {
    const cases: Array<[Record<string, unknown>, string]> = [
      [{ sex: 1, birthday: ms(BIRTHDAY), description: 'd' }, '名字不能为空'],
      [{ name: '', sex: 1, birthday: ms(BIRTHDAY), description: 'd' }, '名字不能为空'],
      [{ name: 'x', birthday: ms(BIRTHDAY), description: 'd' }, '性别不能为空'],
      [{ name: 'x', sex: 1, description: 'd' }, '出生年不能为空'],
      [{ name: 'x', sex: 1, birthday: ms(BIRTHDAY) }, '简介不能为空'],
      [{ name: 'x', sex: 1, birthday: ms(BIRTHDAY), description: '' }, '简介不能为空'],
    ];
    for (const [payload, message] of cases) {
      for (const [method, path] of [
        ['POST', '/infra/demo01-contact/create'],
        ['PUT', '/infra/demo01-contact/update'],
      ] as const) {
        const result = await call(method, path, { body: payload });
        expect([result.code, result.msg], `${method} ${JSON.stringify(payload)}`).toEqual([400, `请求参数不正确:${message}`]);
      }
    }
    expect(await call('DELETE', '/infra/demo01-contact/delete', {})).toMatchObject({ code: 400, msg: '请求参数缺失:id' });
    expect(await call('GET', '/infra/demo01-contact/get', { query: { id: 'abc' } })).toMatchObject({ code: 400 });
    const badPage = await call('GET', '/infra/demo01-contact/page', { query: { pageNo: 0, pageSize: 10 } });
    expect([badPage.code, badPage.msg]).toEqual([400, '请求参数不正确:页码最小值为 1']);
    const bigPage = await call('GET', '/infra/demo01-contact/page', { query: { pageNo: 1, pageSize: 201 } });
    expect([bigPage.code, bigPage.msg]).toEqual([400, '请求参数不正确:每页条数最大值为 200']);
    const smallPage = await call('GET', '/infra/demo01-contact/page', { query: { pageNo: 1, pageSize: 0 } });
    expect([smallPage.code, smallPage.msg]).toEqual([400, '请求参数不正确:每页条数最小值为 1']);
  });

  it('分页：名字模糊、性别相等、创建时间区间、id 倒序、总数；批量删除', async () => {
    const tag = suffix();
    const ids: number[] = [];
    for (let i = 0; i < 3; i++) {
      const created = await call('POST', '/infra/demo01-contact/create', { body: body(`分页${tag}-${i}`, { sex: i === 2 ? 2 : 1 }) });
      ids.push(created.data as number);
    }
    const page = await call('GET', '/infra/demo01-contact/page', { query: pageQuery({ name: tag, pageSize: 2 }) });
    expect(page.code).toBe(0);
    expect(page.data.total).toBe(3);
    expect(page.data.list.map((item: { id: number }) => item.id)).toEqual([ids[2], ids[1]]);
    const second = await call('GET', '/infra/demo01-contact/page', { query: pageQuery({ name: tag, pageSize: 2, pageNo: 2 }) });
    expect(second.data.list.map((item: { id: number }) => item.id)).toEqual([ids[0]]);

    const bySex = await call('GET', '/infra/demo01-contact/page', { query: pageQuery({ name: tag, sex: 2 }) });
    expect(bySex.data.list.map((item: { id: number }) => item.id)).toEqual([ids[2]]);

    const inRange = await call('GET', '/infra/demo01-contact/page', {
      query: pageQuery({ name: tag, 'createTime[0]': '2000-01-01 00:00:00', 'createTime[1]': '2999-01-01 00:00:00' }),
    });
    expect(inRange.data.total).toBe(3);
    const outOfRange = await call('GET', '/infra/demo01-contact/page', {
      query: pageQuery({ name: tag, 'createTime[0]': '2000-01-01 00:00:00', 'createTime[1]': '2000-01-02 00:00:00' }),
    });
    expect(outOfRange.data).toEqual({ list: [], total: 0 });

    // 批量删除：有一个不存在则整体失败，什么都不删
    const failed = await call('DELETE', '/infra/demo01-contact/delete-list', { query: { ids: `${ids[0]},${ids[1]},999999999` } });
    expect([failed.code, failed.msg]).toEqual([1_001_201_000, '示例联系人不存在']);
    expect((await call('GET', '/infra/demo01-contact/page', { query: pageQuery({ name: tag }) })).data.total).toBe(3);
    const done = await call('DELETE', '/infra/demo01-contact/delete-list', { query: { ids: ids.join(',') } });
    expect([done.code, done.data]).toEqual([0, true]);
    expect((await call('GET', '/infra/demo01-contact/page', { query: pageQuery({ name: tag }) })).data).toEqual({ list: [], total: 0 });
    for (const id of ids) {
      expect(await audit('yudao_demo01_contact', id)).toMatchObject({ deleted: '1', updater: '1' });
    }
    // 编号集合为空：MyBatis 生成 IN ()，系统异常
    expect((await call('DELETE', '/infra/demo01-contact/delete-list', { query: { ids: '' } })).code).toBe(500);
  });

  it('导出 xlsx：表头、字典标签、条件、访问日志的结果码与操作类型', async () => {
    const tag = suffix();
    const first = await call('POST', '/infra/demo01-contact/create', { body: body(`导出${tag}-a`, { sex: 1 }) });
    const second = await call('POST', '/infra/demo01-contact/create', { body: body(`导出${tag}-b`, { sex: 2, avatar: 'http://x/y' }) });
    const before = await maxAccessLogId();
    const reply = await send('GET', '/infra/demo01-contact/export-excel', { query: { name: tag } });
    expectAttachment(reply, '示例联系人.xls');
    const sheet = await sheetOf(reply);
    expect(sheet[0]).toEqual(['编号', '名字', '性别', '出生年', '简介', '头像', '创建时间']);
    expect(sheet).toHaveLength(3);
    // id 倒序：b 在前
    expect(sheet[1]?.slice(0, 3)).toEqual([String(second.data), `导出${tag}-b`, '女']);
    expect(sheet[2]?.slice(0, 3)).toEqual([String(first.data), `导出${tag}-a`, '男']);
    expect(sheet[1]?.[3]).toBe(BIRTHDAY);
    expect(sheet[1]?.[4]).toBe('简介');
    expect(sheet[1]?.[5]).toBe('http://x/y');
    expect(sheet[2]?.[5]).toBe('');
    expect(sheet[1]?.[6]).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/);

    // 导出的页大小是 -1（全部），条件照样生效
    const filtered = await sheetOf(await send('GET', '/infra/demo01-contact/export-excel', { query: { name: tag, sex: 1 } }));
    expect(filtered).toHaveLength(2);

    // @Res 直接写响应：没有 CommonResult，访问日志的结果码为 0（成功）、提示为空，操作类型为 EXPORT(5)
    const log = await accessLogAfter(before, '/admin-api/infra/demo01-contact/export-excel');
    expect(log).toMatchObject({ result_code: 0, operate_type: 5, user_id: 1, request_method: 'GET' });
    expect(log.result_msg ?? '').toBe('');

    // 参数不合法时仍按 JSON 报错，不是文件
    const bad = await call('GET', '/infra/demo01-contact/export-excel', { query: { pageNo: 0 } });
    expect([bad.code, bad.msg]).toEqual([400, '请求参数不正确:页码最小值为 1']);
    await call('DELETE', '/infra/demo01-contact/delete-list', { query: { ids: `${first.data},${second.data}` } });
  });
});

describe('demo02 分类树', () => {
  const create = (name: string, parentId: number, extra: Record<string, unknown> = {}) =>
    call('POST', '/infra/demo02-category/create', { body: { name, parentId, ...extra } });

  it('树校验：父级、自己为父、子孙为父、同级重名、有子节点不能删', async () => {
    const tag = suffix();
    const root = (await create(`根${tag}`, 0)).data as number;
    const child = (await create(`子${tag}`, root)).data as number;
    const grandchild = (await create(`孙${tag}`, child)).data as number;

    expect(await audit('yudao_demo02_category', root)).toMatchObject({ creator: '1', updater: '1', tenant_id: TENANT, deleted: '0' });
    expect(await row('SELECT parent_id FROM yudao_demo02_category WHERE id = ?', [String(child)])).toMatchObject({ parent_id: String(root) });

    // 创建：父级不存在、同级重名；不同父级同名可以
    expect(await create(`x${tag}`, 999_999_999)).toMatchObject({ code: 1_001_201_003, msg: '父级示例分类不存在' });
    expect(await create(`子${tag}`, root)).toMatchObject({ code: 1_001_201_005, msg: '已经存在该名字的示例分类' });
    const sameNameElsewhere = await create(`子${tag}`, child);
    expect(sameNameElsewhere.code).toBe(0);

    // 更新
    const update = (id: number, name: string, parentId: number) =>
      call('PUT', '/infra/demo02-category/update', { body: { id, name, parentId } });
    expect(await update(999_999_999, 'x', 0)).toMatchObject({ code: 1_001_201_001, msg: '示例分类不存在' });
    expect(await update(root, `根${tag}`, root)).toMatchObject({ code: 1_001_201_004, msg: '不能设置自己为父示例分类' });
    expect(await update(root, `根${tag}`, child)).toMatchObject({ code: 1_001_201_006, msg: '不能设置自己的子示例分类为父示例分类' });
    expect(await update(root, `根${tag}`, grandchild)).toMatchObject({ code: 1_001_201_006 });
    expect(await update(child, `x${tag}`, 999_999_999)).toMatchObject({ code: 1_001_201_003 });
    // 改名成同级已有的名字；改成自己当前的名字没问题
    expect(await update(grandchild, `子${tag}`, child)).toMatchObject({ code: 1_001_201_005 });
    expect(await update(child, `子${tag}`, root)).toMatchObject({ code: 0, data: true });
    // 移到根下
    expect(await update(grandchild, `孙${tag}-新`, 0)).toMatchObject({ code: 0, data: true });
    expect(await row('SELECT name, parent_id, updater FROM yudao_demo02_category WHERE id = ?', [String(grandchild)])).toMatchObject({
      name: `孙${tag}-新`,
      parent_id: '0',
      updater: '1',
    });

    // 查询
    const got = await call('GET', '/infra/demo02-category/get', { query: { id: child } });
    expect(Object.keys(got.data)).toEqual(['id', 'name', 'parentId', 'createTime']);
    expect(got.data).toMatchObject({ id: child, name: `子${tag}`, parentId: root });
    const list = await call('GET', '/infra/demo02-category/list', { query: { name: tag } });
    expect(list.data.map((item: { id: number }) => item.id)).toEqual([sameNameElsewhere.data, grandchild, child, root]);
    const byParent = await call('GET', '/infra/demo02-category/list', { query: { name: tag, parentId: root } });
    expect(byParent.data.map((item: { id: number }) => item.id)).toEqual([child]);
    const byTime = await call('GET', '/infra/demo02-category/list', {
      query: { name: tag, 'createTime[0]': '2000-01-01 00:00:00', 'createTime[1]': '2000-01-02 00:00:00' },
    });
    expect(byTime.data).toEqual([]);

    // 删除：有子节点不能删；先删子再删父
    expect(await call('DELETE', '/infra/demo02-category/delete', { query: { id: root } })).toMatchObject({
      code: 1_001_201_002,
      msg: '存在存在子示例分类，无法删除',
    });
    expect(await call('DELETE', '/infra/demo02-category/delete', { query: { id: 999_999_999 } })).toMatchObject({ code: 1_001_201_001 });
    expect(await call('DELETE', '/infra/demo02-category/delete', { query: { id: child } })).toMatchObject({ code: 1_001_201_002 });
    expect(await call('DELETE', '/infra/demo02-category/delete', { query: { id: sameNameElsewhere.data } })).toMatchObject({ code: 0 });
    expect(await call('DELETE', '/infra/demo02-category/delete', { query: { id: child } })).toMatchObject({ code: 0, data: true });
    expect(await call('DELETE', '/infra/demo02-category/delete', { query: { id: root } })).toMatchObject({ code: 0 });
    expect(await call('DELETE', '/infra/demo02-category/delete', { query: { id: grandchild } })).toMatchObject({ code: 0 });
    expect(await audit('yudao_demo02_category', root)).toMatchObject({ deleted: '1', updater: '1', creator: '1' });
    expect((await call('GET', '/infra/demo02-category/get', { query: { id: root } })).data).toBeNull();
    expect((await call('GET', '/infra/demo02-category/list', { query: { name: tag } })).data).toEqual([]);
  });

  it('参数校验文案', async () => {
    expect(await call('POST', '/infra/demo02-category/create', { body: { parentId: 0 } })).toMatchObject({
      code: 400,
      msg: '请求参数不正确:名字不能为空',
    });
    expect(await call('POST', '/infra/demo02-category/create', { body: { name: 'x' } })).toMatchObject({
      code: 400,
      msg: '请求参数不正确:父级编号不能为空',
    });
    expect(await call('PUT', '/infra/demo02-category/update', { body: { id: 1, name: '', parentId: 0 } })).toMatchObject({
      code: 400,
      msg: '请求参数不正确:名字不能为空',
    });
    expect(await call('GET', '/infra/demo02-category/list', { query: { parentId: 'x' } })).toMatchObject({ code: 400 });
  });

  it('导出 xlsx：表头与数据；列表接口不分页', async () => {
    const tag = suffix();
    const root = (await create(`导出根${tag}`, 0)).data as number;
    const child = (await create(`导出子${tag}`, root)).data as number;
    const before = await maxAccessLogId();
    const reply = await send('GET', '/infra/demo02-category/export-excel', { query: { name: tag } });
    expectAttachment(reply, '示例分类.xls');
    const sheet = await sheetOf(reply);
    expect(sheet[0]).toEqual(['编号', '名字', '父级编号', '创建时间']);
    expect(sheet.slice(1).map((line) => line.slice(0, 3))).toEqual([
      [String(child), `导出子${tag}`, String(root)],
      [String(root), `导出根${tag}`, '0'],
    ]);
    const log = await accessLogAfter(before, '/admin-api/infra/demo02-category/export-excel');
    expect(log).toMatchObject({ result_code: 0, operate_type: 5 });
    await call('DELETE', '/infra/demo02-category/delete', { query: { id: child } });
    await call('DELETE', '/infra/demo02-category/delete', { query: { id: root } });
  });
});

describe.each(['normal', 'inner'] as const)('demo03 学生主子表 %s', (mode) => {
  const prefix = `/infra/demo03-student-${mode}`;
  const studentBody = (name: string, extra: Record<string, unknown> = {}) => ({
    name,
    sex: 1,
    birthday: ms(BIRTHDAY),
    description: '学生简介',
    ...extra,
  });
  const courses = (studentId: number) =>
    rows('SELECT id, student_id, name, score, creator, updater, tenant_id, deleted FROM yudao_demo03_course WHERE student_id = ? ORDER BY id', [
      String(studentId),
    ]);
  type Line = Record<string, unknown> & { id: number; deleted: string };
  const courseState = async (studentId: number): Promise<Line[]> =>
    (await rows(`SELECT id, name, score, creator, updater, ${bitSql('deleted')} AS deleted FROM yudao_demo03_course WHERE student_id = ? ORDER BY id`, [String(studentId)])).map(
      (line) => ({ ...line, id: Number(line.id), deleted: String(line.deleted) }),
    );
  const gradeState = async (studentId: number): Promise<Line[]> =>
    (await rows(`SELECT id, name, teacher, creator, updater, ${bitSql('deleted')} AS deleted FROM yudao_demo03_grade WHERE student_id = ? ORDER BY id`, [String(studentId)])).map(
      (line) => ({ ...line, id: Number(line.id), deleted: String(line.deleted) }),
    );

  it('创建：学生、课程列表、班级同事务写入；课程 clean 掉审计字段，班级保留请求里的创建人', async () => {
    const name = `学生-${suffix()}`;
    const created = await call('POST', `${prefix}/create`, {
      body: studentBody(name, {
        demo03Courses: [
          { name: '语文', score: 90, creator: '77', createTime: ms('2001-01-01 00:00:00') },
          { name: '数学', score: 80 },
        ],
        demo03Grade: { name: '一班', teacher: '王老师', creator: '88', createTime: ms('2002-02-02 02:02:02') },
      }),
    });
    expect(created.code, JSON.stringify(created)).toBe(0);
    const id = created.data as number;

    expect(await audit('yudao_demo03_student', id)).toMatchObject({ creator: '1', updater: '1', tenant_id: TENANT, deleted: '0' });
    const got = await call('GET', `${prefix}/get`, { query: { id } });
    expect(Object.keys(got.data)).toEqual(['id', 'name', 'sex', 'birthday', 'description', 'createTime']);
    expect(got.data).toMatchObject({ id, name, sex: 1, birthday: ms(BIRTHDAY), description: '学生简介' });

    const courseRows = await courses(id);
    expect(courseRows.map((line) => [line.name, Number(line.score), String(line.creator), String(line.updater), String(line.tenant_id)])).toEqual([
      ['语文', 90, '1', '1', TENANT],
      ['数学', 80, '1', '1', TENANT],
    ]);
    // 课程的 create_time 是当前时间，不是请求里的 2001 年
    expectRecent((await audit('yudao_demo03_course', Number(courseRows[0]?.id))).create_time);

    const grade = (await gradeState(id))[0];
    expect(grade).toMatchObject({ name: '一班', teacher: '王老师', creator: '88', updater: '1', deleted: '0' });
    const gradeAudit = await audit('yudao_demo03_grade', Number(grade?.id));
    expect(gradeAudit.create_time).toBe('2002-02-02 02:02:02');

    // 子表查询接口
    const list = await call('GET', `${prefix}/demo03-course/list-by-student-id`, { query: { studentId: id } });
    expect(list.code).toBe(0);
    expect(list.data).toHaveLength(2);
    expect(Object.keys(list.data[0])).toEqual(['createTime', 'updateTime', 'creator', 'updater', 'deleted', 'id', 'studentId', 'name', 'score']);
    expect(list.data[0]).toMatchObject({ studentId: id, name: '语文', score: 90, creator: '1', updater: '1', deleted: false });
    const gradeReply = await call('GET', `${prefix}/demo03-grade/get-by-student-id`, { query: { studentId: id } });
    expect(Object.keys(gradeReply.data)).toEqual(['createTime', 'updateTime', 'creator', 'updater', 'deleted', 'id', 'studentId', 'name', 'teacher']);
    expect(gradeReply.data).toMatchObject({ studentId: id, name: '一班', teacher: '王老师', creator: '88' });
    expect((await call('GET', `${prefix}/demo03-grade/get-by-student-id`, { query: { studentId: 999_999_999 } })).data).toBeNull();
    expect((await call('GET', `${prefix}/demo03-course/list-by-student-id`, { query: { studentId: 999_999_999 } })).data).toEqual([]);

    await call('DELETE', `${prefix}/delete`, { query: { id } });
  });

  it('修改：课程按编号差异比对（改、增、删），班级按编号改或新增，null 班级不动', async () => {
    const name = `学生-${suffix()}`;
    const id = (
      await call('POST', `${prefix}/create`, {
        body: studentBody(name, {
          demo03Courses: [
            { name: '语文', score: 90 },
            { name: '数学', score: 80 },
          ],
          demo03Grade: { name: '一班', teacher: '王老师', creator: '88' },
        }),
      })
    ).data as number;
    const [keep, drop] = await courseState(id);
    const [gradeBefore] = await gradeState(id);

    const updated = await call('PUT', `${prefix}/update`, {
      body: studentBody(`${name}-改`, {
        id,
        sex: 2,
        demo03Courses: [
          { id: keep?.id, name: '语文2', score: 95, creator: '55' },
          { name: '英语', score: 70 },
        ],
        demo03Grade: { id: gradeBefore?.id, name: '二班', creator: '66' },
      }),
    });
    expect([updated.code, updated.data], JSON.stringify(updated)).toEqual([0, true]);
    expect(await row('SELECT name, sex FROM yudao_demo03_student WHERE id = ?', [String(id)])).toMatchObject({ name: `${name}-改`, sex: '2' });

    const state = await courseState(id);
    expect(state).toHaveLength(3);
    // rows() 把查询值统一成文本
    expect(state[0]).toMatchObject({ id: keep?.id, name: '语文2', score: '95', creator: '1', updater: '1', deleted: '0' });
    expect(state[1]).toMatchObject({ id: drop?.id, name: '数学', deleted: '1' });
    expect(state[2]).toMatchObject({ name: '英语', score: '70', creator: '1', deleted: '0' });
    expect((await call('GET', `${prefix}/demo03-course/list-by-student-id`, { query: { studentId: id } })).data.map((c: { name: string }) => c.name)).toEqual([
      '语文2',
      '英语',
    ]);
    // 班级：teacher 没传保持原值，创建人保持（clean 掉请求里的 66）
    expect((await gradeState(id))[0]).toMatchObject({ id: gradeBefore?.id, name: '二班', teacher: '王老师', creator: '88', updater: '1', deleted: '0' });

    // 班级为 null：不处理（不删除已有班级）；课程为空数组：全部删除
    const cleared = await call('PUT', `${prefix}/update`, { body: studentBody(`${name}-改`, { id, demo03Courses: [], demo03Grade: null }) });
    expect(cleared.code).toBe(0);
    expect((await courseState(id)).map((c) => c.deleted)).toEqual(['1', '1', '1']);
    expect(await gradeState(id)).toHaveLength(1);
    expect((await gradeState(id))[0]).toMatchObject({ deleted: '0', name: '二班' });

    // 班级的编号查不到：插入新班级（旧班级仍在）
    const added = await call('PUT', `${prefix}/update`, {
      body: studentBody(`${name}-改`, { id, demo03Courses: [], demo03Grade: { name: '三班', teacher: '李老师' } }),
    });
    expect(added.code).toBe(0);
    expect((await gradeState(id)).map((g) => g.name)).toEqual(['二班', '三班']);

    // 不存在的学生
    expect(await call('PUT', `${prefix}/update`, { body: studentBody('x', { id: 999_999_999, demo03Courses: [] }) })).toMatchObject({
      code: 1_001_201_007,
      msg: '学生不存在',
    });
    await call('DELETE', `${prefix}/delete`, { query: { id } });
  });

  it('子表字段为 null 或含 null 成员：系统异常，事务整体回滚', async () => {
    const name = `学生-${suffix()}`;
    for (const demo03Courses of [undefined, null, [null]]) {
      const result = await call('POST', `${prefix}/create`, { body: studentBody(name, { demo03Courses }) });
      expect([result.code, result.msg], JSON.stringify(demo03Courses)).toEqual([500, '系统异常']);
    }
    expect((await call('GET', `${prefix}/page`, { query: pageQuery({ name }) })).data).toEqual({ list: [], total: 0 });

    const id = (await call('POST', `${prefix}/create`, { body: studentBody(name, { demo03Courses: [{ name: '语文', score: 1 }] }) })).data as number;
    const failed = await call('PUT', `${prefix}/update`, { body: studentBody(`${name}-坏`, { id, demo03Courses: [null] }) });
    expect(failed.code).toBe(500);
    expect(await row('SELECT name FROM yudao_demo03_student WHERE id = ?', [String(id)])).toMatchObject({ name });
    expect((await courseState(id)).map((c) => c.deleted)).toEqual(['0']);
    await call('DELETE', `${prefix}/delete`, { query: { id } });
  });

  it('校验顺序：嵌套请求体的类型错误先于本表字段的校验，再是校验文案', async () => {
    const valid = studentBody('x', { demo03Courses: [] });
    const cases: Array<[Record<string, unknown>, string]> = [
      [{ ...valid, name: '', demo03Courses: 'x' }, '请求参数类型错误:demo03Courses'],
      [{ ...valid, name: '', demo03Courses: [1] }, '请求参数类型错误:demo03Courses[0]'],
      // 标量格式错误是 InvalidFormatException，Java 文案取错误值而非路径（GlobalExceptionHandler.java:197-199）
      [{ ...valid, name: '', demo03Grade: { studentId: 'abc' } }, '请求参数类型错误:abc'],
      [{ ...valid, demo03Courses: [{ score: 'x' }] }, '请求参数类型错误:x'],
      [{ ...valid, name: undefined }, '请求参数不正确:名字不能为空'],
      [{ ...valid, sex: undefined }, '请求参数不正确:性别不能为空'],
      [{ ...valid, birthday: undefined }, '请求参数不正确:出生日期不能为空'],
      [{ ...valid, description: '' }, '请求参数不正确:简介不能为空'],
    ];
    for (const [payload, message] of cases) {
      for (const [method, path] of [
        ['POST', `${prefix}/create`],
        ['PUT', `${prefix}/update`],
      ] as const) {
        const result = await call(method, path, { body: payload });
        expect([result.code, result.msg], `${method} ${JSON.stringify(payload)}`).toEqual([400, message]);
      }
    }
  });

  it('分页、导出 xlsx、批量删除与级联删除', async () => {
    const tag = suffix();
    const ids: number[] = [];
    for (let i = 0; i < 3; i++) {
      const created = await call('POST', `${prefix}/create`, {
        body: studentBody(`分页${tag}-${i}`, {
          sex: i === 2 ? 2 : 1,
          description: i === 0 ? '特别简介' : '普通',
          demo03Courses: [{ name: `课${i}`, score: i }],
          demo03Grade: { name: `班${i}`, teacher: '老师' },
        }),
      });
      expect(created.code).toBe(0);
      ids.push(created.data as number);
    }
    const page = await call('GET', `${prefix}/page`, { query: pageQuery({ name: tag, pageSize: 2 }) });
    expect(page.data.total).toBe(3);
    expect(page.data.list.map((item: { id: number }) => item.id)).toEqual([ids[2], ids[1]]);
    expect((await call('GET', `${prefix}/page`, { query: pageQuery({ name: tag, sex: 2 }) })).data.list.map((item: { id: number }) => item.id)).toEqual([ids[2]]);
    // 简介是 eqIfPresent（Demo03StudentNormalMapper.java:22），部分匹配查不到
    expect(
      (await call('GET', `${prefix}/page`, { query: pageQuery({ name: tag, description: '特别简介' }) })).data.list.map((item: { id: number }) => item.id),
    ).toEqual([ids[0]]);
    expect((await call('GET', `${prefix}/page`, { query: pageQuery({ name: tag, description: '特别' }) })).data).toEqual({ list: [], total: 0 });
    expect(
      (await call('GET', `${prefix}/page`, { query: pageQuery({ name: tag, 'createTime[0]': '2000-01-01 00:00:00', 'createTime[1]': '2000-01-02 00:00:00' }) })).data,
    ).toEqual({ list: [], total: 0 });
    expect(await call('GET', `${prefix}/page`, { query: { pageNo: 0 } })).toMatchObject({ code: 400, msg: '请求参数不正确:页码最小值为 1' });

    const before = await maxAccessLogId();
    const reply = await send('GET', `${prefix}/export-excel`, { query: { name: tag } });
    expectAttachment(reply, '学生.xls');
    const sheet = await sheetOf(reply);
    expect(sheet[0]).toEqual(['编号', '名字', '性别', '出生日期', '简介', '创建时间']);
    expect(sheet.slice(1).map((line) => line.slice(0, 3))).toEqual([
      [String(ids[2]), `分页${tag}-2`, '女'],
      [String(ids[1]), `分页${tag}-1`, '男'],
      [String(ids[0]), `分页${tag}-0`, '男'],
    ]);
    expect(sheet[1]?.[3]).toBe(BIRTHDAY);
    expect(sheet[3]?.[4]).toBe('特别简介');
    expect(await accessLogAfter(before, `/admin-api${prefix}/export-excel`)).toMatchObject({ result_code: 0, operate_type: 5 });

    // 给课程的 updater 打上标记：级联删除走 delete(Wrapper)，不填充更新人，标记应保留；学生本身走 deleteById，更新人被填充
    await exec(db, "UPDATE yudao_demo03_course SET updater = '66' WHERE student_id = ?", [String(ids[0])]);
    await exec(db, "UPDATE yudao_demo03_grade SET updater = '67' WHERE student_id = ?", [String(ids[0])]);
    await exec(db, "UPDATE yudao_demo03_student SET updater = '68' WHERE id = ?", [String(ids[0])]);
    const single = await call('DELETE', `${prefix}/delete`, { query: { id: ids[0] as number } });
    expect([single.code, single.data]).toEqual([0, true]);
    expect(await audit('yudao_demo03_student', ids[0] as number)).toMatchObject({ deleted: '1', updater: '1' });
    expect(await courseState(ids[0] as number)).toMatchObject([{ deleted: '1', updater: '66' }]);
    expect(await gradeState(ids[0] as number)).toMatchObject([{ deleted: '1', updater: '67' }]);
    expect(await call('DELETE', `${prefix}/delete`, { query: { id: ids[0] as number } })).toMatchObject({ code: 1_001_201_007, msg: '学生不存在' });
    expect((await call('GET', `${prefix}/get`, { query: { id: ids[0] as number } })).data).toBeNull();
    expect((await call('GET', `${prefix}/demo03-course/list-by-student-id`, { query: { studentId: ids[0] as number } })).data).toEqual([]);
    expect((await call('GET', `${prefix}/demo03-grade/get-by-student-id`, { query: { studentId: ids[0] as number } })).data).toBeNull();

    // 批量：有不存在的、重复编号都按不存在；成功后课程与班级一起删除
    const rest = ids.slice(1);
    expect(await call('DELETE', `${prefix}/delete-list`, { query: { ids: `${rest.join(',')},999999999` } })).toMatchObject({ code: 1_001_201_007 });
    expect(await call('DELETE', `${prefix}/delete-list`, { query: { ids: `${rest[0]},${rest[0]}` } })).toMatchObject({ code: 1_001_201_007 });
    expect((await call('GET', `${prefix}/page`, { query: pageQuery({ name: tag }) })).data.total).toBe(2);
    const done = await call('DELETE', `${prefix}/delete-list`, { query: { ids: rest.join(',') } });
    expect([done.code, done.data]).toEqual([0, true]);
    for (const id of rest) {
      expect(await audit('yudao_demo03_student', id)).toMatchObject({ deleted: '1', updater: '1' });
      expect((await courseState(id)).every((c) => c.deleted === '1')).toBe(true);
      expect((await gradeState(id)).every((g) => g.deleted === '1')).toBe(true);
    }
    expect((await call('GET', `${prefix}/page`, { query: pageQuery({ name: tag }) })).data).toEqual({ list: [], total: 0 });
    expect((await call('DELETE', `${prefix}/delete-list`, { query: { ids: '' } })).code).toBe(500);
  });
});

describe('demo03 学生 erp：学生与子表独立接口', () => {
  const prefix = '/infra/demo03-student-erp';
  const studentBody = (name: string, extra: Record<string, unknown> = {}) => ({
    name,
    sex: 2,
    birthday: ms(BIRTHDAY),
    description: '简介',
    ...extra,
  });

  it('学生增改查：不带子表，校验文案同 Java', async () => {
    const name = `erp学生-${suffix()}`;
    const created = await call('POST', `${prefix}/create`, { body: studentBody(name, { demo03Courses: [{ name: '忽略', score: 1 }] }) });
    expect(created.code).toBe(0);
    const id = created.data as number;
    expect(await audit('yudao_demo03_student', id)).toMatchObject({ creator: '1', updater: '1', tenant_id: TENANT, deleted: '0' });
    expect(await rows('SELECT id FROM yudao_demo03_course WHERE student_id = ?', [String(id)])).toEqual([]);
    expect((await call('GET', `${prefix}/get`, { query: { id } })).data).toMatchObject({ id, name, sex: 2, birthday: ms(BIRTHDAY) });

    expect(await call('PUT', `${prefix}/update`, { body: studentBody(`${name}-改`, { id, sex: 1 }) })).toMatchObject({ code: 0, data: true });
    expect(await row('SELECT name, sex FROM yudao_demo03_student WHERE id = ?', [String(id)])).toMatchObject({ name: `${name}-改`, sex: '1' });
    expect(await call('PUT', `${prefix}/update`, { body: studentBody('x', { id: 999_999_999 }) })).toMatchObject({ code: 1_001_201_007 });

    for (const [payload, message] of [
      [{ ...studentBody('x'), name: undefined }, '名字不能为空'],
      [{ ...studentBody('x'), sex: undefined }, '性别不能为空'],
      [{ ...studentBody('x'), birthday: undefined }, '出生日期不能为空'],
      [{ ...studentBody('x'), description: undefined }, '简介不能为空'],
    ] as const) {
      expect(await call('POST', `${prefix}/create`, { body: payload })).toMatchObject({ code: 400, msg: `请求参数不正确:${message}` });
    }
    await call('DELETE', `${prefix}/delete`, { query: { id } });
  });

  it('课程：独立增删改查与分页；创建保留请求里的审计字段，修改与删除清掉', async () => {
    const student = (await call('POST', `${prefix}/create`, { body: studentBody(`erp学生-${suffix()}`) })).data as number;
    const created = await call('POST', `${prefix}/demo03-course/create`, {
      body: { studentId: student, name: '语文', score: 90, creator: '77', updater: '78', createTime: ms('2001-01-01 00:00:00') },
    });
    expect(created.code, JSON.stringify(created)).toBe(0);
    const courseId = created.data as number;
    expect(await audit('yudao_demo03_course', courseId)).toMatchObject({ creator: '77', updater: '78', deleted: '0', tenant_id: TENANT });
    expect((await audit('yudao_demo03_course', courseId)).create_time).toBe('2001-01-01 00:00:00');
    // 不带审计字段：取当前时间与登录用户
    const second = (await call('POST', `${prefix}/demo03-course/create`, { body: { studentId: student, name: '数学', score: 80 } })).data as number;
    expect(await audit('yudao_demo03_course', second)).toMatchObject({ creator: '1', updater: '1' });
    expectRecent((await audit('yudao_demo03_course', second)).create_time);

    const got = await call('GET', `${prefix}/demo03-course/get`, { query: { id: courseId } });
    expect(Object.keys(got.data)).toEqual(['createTime', 'updateTime', 'creator', 'updater', 'deleted', 'id', 'studentId', 'name', 'score']);
    expect(got.data).toMatchObject({ id: courseId, studentId: student, name: '语文', score: 90, creator: '77', updater: '78', createTime: ms('2001-01-01 00:00:00') });
    expect((await call('GET', `${prefix}/demo03-course/get`, { query: { id: 999_999_999 } })).data).toBeNull();

    // 分页：id 倒序，页码页大小不校验（没有 @Valid）
    const page = await call('GET', `${prefix}/demo03-course/page`, { query: pageQuery({ studentId: student, pageSize: 1 }) });
    expect(page.data.total).toBe(2);
    expect(page.data.list.map((item: { id: number }) => item.id)).toEqual([second]);
    expect((await call('GET', `${prefix}/demo03-course/page`, { query: pageQuery({ studentId: student, pageSize: 1, pageNo: 2 }) })).data.list.map((item: { id: number }) => item.id)).toEqual([courseId]);
    expect(await call('GET', `${prefix}/demo03-course/page`, { query: pageQuery({}) })).toMatchObject({ code: 400, msg: '请求参数缺失:studentId' });

    // 修改：清掉请求里的审计字段，只写非 null 的字段
    const updated = await call('PUT', `${prefix}/demo03-course/update`, { body: { id: courseId, studentId: student, name: '语文2', creator: '99', updater: '98' } });
    expect([updated.code, updated.data]).toEqual([0, true]);
    expect(await row('SELECT name, score, creator, updater FROM yudao_demo03_course WHERE id = ?', [String(courseId)])).toMatchObject({
      name: '语文2',
      score: '90',
      creator: '77',
      updater: '1',
    });
    expect(await call('PUT', `${prefix}/demo03-course/update`, { body: { id: 999_999_999, name: 'x' } })).toMatchObject({
      code: 1_001_201_008,
      msg: '学生课程不存在',
    });
    expect(await call('PUT', `${prefix}/demo03-course/update`, { body: { name: 'x' } })).toMatchObject({ code: 1_001_201_008 });

    // 删除：不校验存在；单个走 deleteById 填充更新人
    expect(await call('DELETE', `${prefix}/demo03-course/delete`, { query: { id: courseId } })).toMatchObject({ code: 0, data: true });
    expect(await audit('yudao_demo03_course', courseId)).toMatchObject({ deleted: '1', updater: '1' });
    expect(await call('DELETE', `${prefix}/demo03-course/delete`, { query: { id: 999_999_999 } })).toMatchObject({ code: 0, data: true });
    expect((await call('GET', `${prefix}/demo03-course/get`, { query: { id: courseId } })).data).toBeNull();
    expect(await call('DELETE', `${prefix}/demo03-course/delete-list`, { query: { ids: `${second},999999999` } })).toMatchObject({ code: 0, data: true });
    expect(await audit('yudao_demo03_course', second)).toMatchObject({ deleted: '1' });
    expect((await call('GET', `${prefix}/demo03-course/page`, { query: pageQuery({ studentId: student }) })).data).toEqual({ list: [], total: 0 });
    expect((await call('DELETE', `${prefix}/demo03-course/delete-list`, { query: { ids: '' } })).code).toBe(500);
    await call('DELETE', `${prefix}/delete`, { query: { id: student } });
  });

  it('班级：每个学生一个；独立增删改查与分页', async () => {
    const student = (await call('POST', `${prefix}/create`, { body: studentBody(`erp学生-${suffix()}`) })).data as number;
    const created = await call('POST', `${prefix}/demo03-grade/create`, { body: { studentId: student, name: '一班', teacher: '王老师', creator: '88' } });
    expect(created.code, JSON.stringify(created)).toBe(0);
    const gradeId = created.data as number;
    expect(await audit('yudao_demo03_grade', gradeId)).toMatchObject({ creator: '88', updater: '1', deleted: '0', tenant_id: TENANT });
    expect(await call('POST', `${prefix}/demo03-grade/create`, { body: { studentId: student, name: '二班' } })).toMatchObject({
      code: 1_001_201_010,
      msg: '学生班级已存在',
    });

    const got = await call('GET', `${prefix}/demo03-grade/get`, { query: { id: gradeId } });
    expect(Object.keys(got.data)).toEqual(['createTime', 'updateTime', 'creator', 'updater', 'deleted', 'id', 'studentId', 'name', 'teacher']);
    expect(got.data).toMatchObject({ id: gradeId, studentId: student, name: '一班', teacher: '王老师', creator: '88' });
    const page = await call('GET', `${prefix}/demo03-grade/page`, { query: pageQuery({ studentId: student }) });
    expect(page.data.total).toBe(1);
    expect(page.data.list.map((item: { id: number }) => item.id)).toEqual([gradeId]);

    expect(await call('PUT', `${prefix}/demo03-grade/update`, { body: { id: gradeId, name: '二班', creator: '99' } })).toMatchObject({ code: 0, data: true });
    expect(await row('SELECT name, teacher, creator, updater FROM yudao_demo03_grade WHERE id = ?', [String(gradeId)])).toMatchObject({
      name: '二班',
      teacher: '王老师',
      creator: '88',
      updater: '1',
    });
    expect(await call('PUT', `${prefix}/demo03-grade/update`, { body: { id: 999_999_999 } })).toMatchObject({ code: 1_001_201_009, msg: '学生班级不存在' });

    expect(await call('DELETE', `${prefix}/demo03-grade/delete`, { query: { id: gradeId } })).toMatchObject({ code: 0, data: true });
    expect(await audit('yudao_demo03_grade', gradeId)).toMatchObject({ deleted: '1', updater: '1' });
    expect((await call('GET', `${prefix}/demo03-grade/get`, { query: { id: gradeId } })).data).toBeNull();
    // 删除后同一学生可以再建班级
    // teacher 列 NOT NULL 无默认值，Demo03GradeDO 也没有校验：不传时插入省略该列，数据库拒绝（同 Java 的系统异常）
    expect((await call('POST', `${prefix}/demo03-grade/create`, { body: { studentId: student, name: '三班' } })).code).toBe(500);
    const again = await call('POST', `${prefix}/demo03-grade/create`, { body: { studentId: student, name: '三班', teacher: '李老师' } });
    expect(again.code, JSON.stringify(again)).toBe(0);
    expect(await call('DELETE', `${prefix}/demo03-grade/delete-list`, { query: { ids: `${again.data},999999999` } })).toMatchObject({ code: 0, data: true });
    expect((await call('DELETE', `${prefix}/demo03-grade/delete-list`, { query: { ids: '' } })).code).toBe(500);
    await call('DELETE', `${prefix}/delete`, { query: { id: student } });
  });

  it('删除学生级联删除课程与班级（不填充子表更新人）；批量与不存在', async () => {
    const mk = async () => {
      const id = (await call('POST', `${prefix}/create`, { body: studentBody(`erp学生-${suffix()}`) })).data as number;
      const course = (await call('POST', `${prefix}/demo03-course/create`, { body: { studentId: id, name: '语文', score: 1, updater: '66' } })).data as number;
      const grade = (await call('POST', `${prefix}/demo03-grade/create`, { body: { studentId: id, name: '一班', teacher: '王老师', updater: '67' } })).data as number;
      return { id, course, grade };
    };
    const a = await mk();
    const b = await mk();
    const c = await mk();

    expect(await call('DELETE', `${prefix}/delete`, { query: { id: a.id } })).toMatchObject({ code: 0, data: true });
    expect(await audit('yudao_demo03_student', a.id)).toMatchObject({ deleted: '1', updater: '1' });
    expect(await audit('yudao_demo03_course', a.course)).toMatchObject({ deleted: '1', updater: '66' });
    expect(await audit('yudao_demo03_grade', a.grade)).toMatchObject({ deleted: '1', updater: '67' });
    expect(await call('DELETE', `${prefix}/delete`, { query: { id: a.id } })).toMatchObject({ code: 1_001_201_007 });

    expect(await call('DELETE', `${prefix}/delete-list`, { query: { ids: `${b.id},${c.id},999999999` } })).toMatchObject({ code: 1_001_201_007 });
    expect(await audit('yudao_demo03_student', b.id)).toMatchObject({ deleted: '0' });
    expect(await call('DELETE', `${prefix}/delete-list`, { query: { ids: `${b.id},${c.id}` } })).toMatchObject({ code: 0, data: true });
    for (const item of [b, c]) {
      expect(await audit('yudao_demo03_student', item.id)).toMatchObject({ deleted: '1', updater: '1' });
      expect(await audit('yudao_demo03_course', item.course)).toMatchObject({ deleted: '1', updater: '66' });
      expect(await audit('yudao_demo03_grade', item.grade)).toMatchObject({ deleted: '1', updater: '67' });
    }
    expect((await call('DELETE', `${prefix}/delete-list`, { query: { ids: '' } })).code).toBe(500);
  });

  it('分页与导出 xlsx', async () => {
    const tag = suffix();
    const ids: number[] = [];
    for (let i = 0; i < 2; i++) {
      ids.push((await call('POST', `${prefix}/create`, { body: studentBody(`erp分页${tag}-${i}`, { sex: i + 1 }) })).data as number);
    }
    const page = await call('GET', `${prefix}/page`, { query: pageQuery({ name: tag }) });
    expect(page.data.total).toBe(2);
    expect(page.data.list.map((item: { id: number }) => item.id)).toEqual([ids[1], ids[0]]);
    const reply = await send('GET', `${prefix}/export-excel`, { query: { name: tag } });
    expectAttachment(reply, '学生.xls');
    const sheet = await sheetOf(reply);
    expect(sheet[0]).toEqual(['编号', '名字', '性别', '出生日期', '简介', '创建时间']);
    expect(sheet.slice(1).map((line) => line.slice(0, 3))).toEqual([
      [String(ids[1]), `erp分页${tag}-1`, '女'],
      [String(ids[0]), `erp分页${tag}-0`, '男'],
    ]);
    await call('DELETE', `${prefix}/delete-list`, { query: { ids: ids.join(',') } });
  });
});
