/**
 * OAuth2 开放接口与用户接口在真库、真 Redis、真 HTTP 上的链路（对照 Java OAuth2OpenController、OAuth2UserController）：
 * 授权码、简化、密码、刷新、客户端模式，check-token 与撤销，批准记录，以及按 scope 控制的用户接口。
 * 同时断言响应（code、msg、蛇形字段名与顺序）与库表（授权码、批准、访问令牌、刷新令牌及其 scopes、审计列）。
 */
import 'reflect-metadata';

import type { INestApplication } from '@nestjs/common';
import type { DataSource } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { OAuth2TokenService } from '../../src/system/oauth2/oauth2-token.service.js';
import { startHttpApp } from './http-app.js';
import { bitSql, connect, createTenant, createUser, disconnect, exec, insertId, isPostgres, isSqlServer, suffix } from './support.js';

type Resources = Awaited<ReturnType<typeof connect>>;
type Row = Record<string, unknown>;

interface Reply {
  status: number;
  code: number;
  msg: string;
  data: unknown;
  raw: string;
}

interface CallOptions {
  tenant?: bigint | null;
  bearer?: string;
  basic?: readonly [string, string] | null;
  query?: Record<string, string>;
  form?: Record<string, string>;
  json?: unknown;
}

let resources: Resources;
let db: DataSource;
let app: INestApplication;
let base = '';

const tag = suffix();
let tenantA: bigint;
let tenantB: bigint;
let client: ClientCred;
let otherClient: ClientCred;
let passwordOnlyClient: ClientCred;
let disabledClient: ClientCred;
const REDIRECT = 'https://app.example.com/cb';
const REDIRECT_2 = 'https://app.example.com/cb2';

interface ClientCred {
  id: string;
  secret: string;
}

async function call(method: string, path: string, options: CallOptions = {}): Promise<Reply> {
  const headers: Record<string, string> = {};
  const tenant = options.tenant === undefined ? tenantA : options.tenant;
  if (tenant !== null) {
    headers['tenant-id'] = tenant.toString();
  }
  if (options.bearer !== undefined) {
    headers.authorization = `Bearer ${options.bearer}`;
  } else if (options.basic !== undefined && options.basic !== null) {
    headers.authorization = `Basic ${Buffer.from(`${options.basic[0]}:${options.basic[1]}`).toString('base64')}`;
  }
  let body: string | undefined;
  if (options.form !== undefined) {
    headers['content-type'] = 'application/x-www-form-urlencoded';
    body = new URLSearchParams(options.form).toString();
  } else if (options.json !== undefined) {
    headers['content-type'] = 'application/json';
    body = JSON.stringify(options.json);
  }
  const query = options.query === undefined ? '' : `?${new URLSearchParams(options.query).toString()}`;
  const response = await fetch(`${base}/admin-api${path}${query}`, { method, headers, body });
  const raw = await response.text();
  const parsed = JSON.parse(raw) as { code: number; msg: string; data: unknown };
  return { status: response.status, code: parsed.code, msg: parsed.msg, data: parsed.data, raw };
}

const basicOf = (item: ClientCred): readonly [string, string] => [item.id, item.secret];

function asRecord(value: unknown): Record<string, unknown> {
  expect(value).toBeTypeOf('object');
  expect(value).not.toBeNull();
  return value as Record<string, unknown>;
}

/** bit 列经 bitSql 取成整数，驱动按文本返回，这里统一成数字。 */
const NUMERIC_COLUMNS = new Set(['deleted', 'approved', 'user_type', 'sex']);

async function rows(sql: string, parameters: unknown[]): Promise<Row[]> {
  const found = await exec<Row[]>(db, sql, parameters);
  return found.map((row) =>
    Object.fromEntries(Object.entries(row).map(([key, value]) => [key, NUMERIC_COLUMNS.has(key) && value !== null ? Number(value) : value])),
  );
}

async function one(sql: string, parameters: unknown[]): Promise<Row> {
  const found = await rows(sql, parameters);
  expect(found).toHaveLength(1);
  return found[0] as Row;
}

const textOf = (column: string): string => `CAST(${column} AS ${isPostgres() ? 'TEXT' : isSqlServer() ? 'NVARCHAR(MAX)' : 'CHAR'})`;
/** 库里的本地时间文本按 UTC 解析成秒，只用于同一行两个时间之差，与进程时区无关。 */
const seconds = (value: unknown): number => Date.parse(`${String(value).replace(' ', 'T')}Z`) / 1000;

async function createClient(overrides: Partial<Record<string, string | number>> = {}): Promise<ClientCred> {
  const id = `it-${suffix()}-${tag}`;
  const secret = `sec-${suffix()}`;
  const values = {
    name: `应用-${id}`,
    logo: 'https://app.example.com/logo.png',
    status: 0,
    redirect_uris: JSON.stringify([REDIRECT, REDIRECT_2]),
    authorized_grant_types: JSON.stringify(['password', 'authorization_code', 'implicit', 'refresh_token', 'client_credentials']),
    scopes: JSON.stringify(['user.read', 'user.write', 'profile']),
    auto_approve_scopes: JSON.stringify(['user.read']),
    additional_information: JSON.stringify({ tag: 'x', n: 1 }),
    ...overrides,
  };
  await insertId(
    db,
    'INSERT INTO system_oauth2_client (client_id, secret, name, logo, status, access_token_validity_seconds, ' +
      'refresh_token_validity_seconds, redirect_uris, authorized_grant_types, scopes, auto_approve_scopes, additional_information) ' +
      'VALUES (?, ?, ?, ?, ?, 1800, 43200, ?, ?, ?, ?, ?)',
    [
      id,
      secret,
      values.name,
      values.logo,
      values.status,
      values.redirect_uris,
      values.authorized_grant_types,
      values.scopes,
      values.auto_approve_scopes,
      values.additional_information,
    ],
  );
  return { id, secret };
}

interface Account {
  userId: bigint;
  username: string;
  password: string;
}

async function createAccount(tenantId: bigint): Promise<Account> {
  const username = `u${suffix()}`;
  const password = 'pass1234';
  return { userId: await createUser(db, tenantId, username, password), username, password };
}

/** 给用户一个「全部数据权限」的角色：没有角色的用户只能看到自己（Java 数据权限），部门、唯一性校验都查不到别人的行。 */
async function grantAllData(tenantId: bigint, userId: bigint): Promise<void> {
  const roleId = await insertId(
    db,
    'INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) VALUES (?, ?, 1, 1, ?, 0, 2, ?)',
    [`it-${suffix()}`, `it_${suffix()}`, '', tenantId.toString()],
  );
  await insertId(db, 'INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES (?, ?, ?)', [
    userId.toString(),
    roleId.toString(),
    tenantId.toString(),
  ]);
}

/** 管理后台登录令牌（scopes 为 NULL，用户接口没有 scope）。 */
async function login(account: Account, tenant: bigint = tenantA): Promise<string> {
  const reply = await call('POST', '/system/auth/login', { tenant, json: { username: account.username, password: account.password } });
  expect(reply.code).toBe(0);
  return String(asRecord(reply.data).accessToken);
}

/** 密码模式取带 scope 的访问令牌。 */
async function passwordToken(account: Account, scope: string, using = client): Promise<Record<string, unknown>> {
  const reply = await call('POST', '/system/oauth2/token', {
    basic: basicOf(using),
    form: { grant_type: 'password', username: account.username, password: account.password, scope },
  });
  expect(reply.code, reply.raw).toBe(0);
  return asRecord(reply.data);
}

interface AuthorizeInput {
  responseType?: string;
  clientId?: string;
  scope?: string;
  redirectUri?: string;
  autoApprove: boolean;
  state?: string;
  using?: ClientCred;
}

function authorize(bearer: string, input: AuthorizeInput): Promise<Reply> {
  const form: Record<string, string> = {
    response_type: input.responseType ?? 'code',
    client_id: input.clientId ?? (input.using ?? client).id,
    redirect_uri: input.redirectUri ?? REDIRECT,
    auto_approve: String(input.autoApprove),
  };
  if (input.scope !== undefined) {
    form.scope = input.scope;
  }
  if (input.state !== undefined) {
    form.state = input.state;
  }
  return call('POST', '/system/oauth2/authorize', { bearer, form });
}

/** 自动授权取授权码。 */
async function issueCode(bearer: string, extra: Partial<AuthorizeInput> = {}): Promise<string> {
  const reply = await authorize(bearer, { autoApprove: true, scope: '{"user.read":true}', ...extra });
  expect(reply.code, reply.raw).toBe(0);
  const code = new URL(String(reply.data)).searchParams.get('code');
  expect(code).toMatch(/^[0-9a-f]{32}$/);
  return code ?? '';
}

function exchange(code: string, extra: Record<string, string> = {}, using = client): Promise<Reply> {
  return call('POST', '/system/oauth2/token', {
    basic: basicOf(using),
    form: { grant_type: 'authorization_code', code, redirect_uri: REDIRECT, ...extra },
  });
}

function approveRows(userId: bigint, clientId: string): Promise<Row[]> {
  return rows(
    `SELECT id, scope, ${bitSql('approved')} AS approved, creator, updater, ${bitSql('deleted')} AS deleted, tenant_id, ` +
      `${textOf('expires_time')} AS expires_time, ${textOf('create_time')} AS create_time, ${textOf('update_time')} AS update_time ` +
      'FROM system_oauth2_approve WHERE user_id = ? AND client_id = ? ORDER BY id',
    [userId.toString(), clientId],
  );
}

function accessRow(accessToken: string): Promise<Row> {
  return one(
    `SELECT id, user_id, user_type, refresh_token, client_id, scopes, creator, updater, ${bitSql('deleted')} AS deleted, tenant_id, ` +
      `${textOf('expires_time')} AS expires_time, ${textOf('create_time')} AS create_time FROM system_oauth2_access_token WHERE access_token = ?`,
    [accessToken],
  );
}

function refreshRow(refreshToken: string): Promise<Row> {
  return one(
    `SELECT id, user_id, user_type, client_id, scopes, creator, updater, ${bitSql('deleted')} AS deleted, tenant_id, ` +
      `${textOf('expires_time')} AS expires_time, ${textOf('create_time')} AS create_time FROM system_oauth2_refresh_token WHERE refresh_token = ?`,
    [refreshToken],
  );
}

function codeRow(code: string): Promise<Row> {
  return one(
    `SELECT user_id, user_type, client_id, scopes, redirect_uri, state, creator, updater, ${bitSql('deleted')} AS deleted, tenant_id, ` +
      `${textOf('expires_time')} AS expires_time, ${textOf('create_time')} AS create_time FROM system_oauth2_code WHERE code = ?`,
    [code],
  );
}

function unixNow(): number {
  return Date.now() / 1000;
}

beforeAll(async () => {
  resources = await connect();
  db = resources.dataSource;
  tenantA = await createTenant(db, `it-open-a-${tag}`);
  tenantB = await createTenant(db, `it-open-b-${tag}`);
  client = await createClient();
  otherClient = await createClient();
  passwordOnlyClient = await createClient({ authorized_grant_types: JSON.stringify(['password']) });
  disabledClient = await createClient({ status: 1 });
  app = await startHttpApp(resources);
  base = await app.getUrl();
}, 120_000);

afterAll(async () => {
  // 启动失败时 app、resources 可能还没赋值
  await (app as INestApplication | undefined)?.close();
  if ((resources as Resources | undefined) !== undefined) {
    await disconnect(resources);
  }
});

describe('授权码模式', () => {
  it('GET authorize 取客户端与已批准范围；自动授权发码、写批准；code 换令牌且只能用一次', async () => {
    const account = await createAccount(tenantA);
    const bearer = await login(account);

    const info = await call('GET', '/system/oauth2/authorize', { bearer, query: { clientId: client.id } });
    expect(info.code).toBe(0);
    expect(Object.keys(asRecord(info.data))).toEqual(['client', 'scopes']);
    expect(asRecord(info.data).client).toEqual({ name: `应用-${client.id}`, logo: 'https://app.example.com/logo.png' });
    expect(asRecord(info.data).scopes).toEqual([
      { key: 'user.read', value: false },
      { key: 'user.write', value: false },
      { key: 'profile', value: false },
    ]);

    const issued = await authorize(bearer, { autoApprove: true, scope: '{"user.read":true}', state: 'st-1' });
    expect(issued.code, issued.raw).toBe(0);
    const url = new URL(String(issued.data));
    expect(`${url.origin}${url.pathname}`).toBe(REDIRECT);
    expect([...url.searchParams.keys()]).toEqual(['code', 'state']);
    expect(url.searchParams.get('state')).toBe('st-1');
    const code = url.searchParams.get('code') ?? '';
    expect(code).toMatch(/^[0-9a-f]{32}$/);

    const row = await codeRow(code);
    expect(row).toMatchObject({
      user_id: account.userId.toString(),
      user_type: 2,
      client_id: client.id,
      scopes: '["user.read"]',
      redirect_uri: REDIRECT,
      state: 'st-1',
      creator: account.userId.toString(),
      updater: account.userId.toString(),
      deleted: 0,
    });
    expect(String(row.tenant_id)).toBe(tenantA.toString());
    expect(seconds(row.expires_time) - seconds(row.create_time)).toBeGreaterThanOrEqual(299);
    expect(seconds(row.expires_time) - seconds(row.create_time)).toBeLessThanOrEqual(301);

    // 自动授权也写批准记录（gh-877）；授权页随后显示已批准
    const approves = await approveRows(account.userId, client.id);
    expect(approves).toHaveLength(1);
    expect(approves[0]).toMatchObject({ scope: 'user.read', approved: 1, creator: account.userId.toString(), deleted: 0 });
    expect(String(approves[0]?.tenant_id)).toBe(tenantA.toString());
    const after = await call('GET', '/system/oauth2/authorize', { bearer, query: { clientId: client.id } });
    expect(asRecord(after.data).scopes).toEqual([
      { key: 'user.read', value: true },
      { key: 'user.write', value: false },
      { key: 'profile', value: false },
    ]);

    // 换令牌
    const token = await exchange(code, { state: 'st-1' });
    expect(token.code, token.raw).toBe(0);
    const data = asRecord(token.data);
    expect(Object.keys(data)).toEqual(['access_token', 'refresh_token', 'token_type', 'expires_in', 'scope']);
    expect(data.access_token).toMatch(/^[0-9a-f]{32}$/);
    expect(data.refresh_token).toMatch(/^[0-9a-f]{32}$/);
    expect(data.token_type).toBe('bearer');
    expect(Number(data.expires_in)).toBeGreaterThanOrEqual(1798);
    expect(Number(data.expires_in)).toBeLessThanOrEqual(1800);
    expect(data.scope).toBe('user.read');

    const access = await accessRow(String(data.access_token));
    expect(access).toMatchObject({
      user_id: account.userId.toString(),
      user_type: 2,
      refresh_token: data.refresh_token,
      client_id: client.id,
      scopes: '["user.read"]',
      creator: null,
      deleted: 0,
    });
    expect(String(access.tenant_id)).toBe(tenantA.toString());
    expect(seconds(access.expires_time) - seconds(access.create_time)).toBeGreaterThanOrEqual(1799);
    expect(seconds(access.expires_time) - seconds(access.create_time)).toBeLessThanOrEqual(1801);
    const refresh = await refreshRow(String(data.refresh_token));
    expect(refresh).toMatchObject({ user_id: account.userId.toString(), client_id: client.id, scopes: '["user.read"]', deleted: 0 });
    expect(seconds(refresh.expires_time) - seconds(refresh.create_time)).toBeGreaterThanOrEqual(43199);
    expect(seconds(refresh.expires_time) - seconds(refresh.create_time)).toBeLessThanOrEqual(43201);

    // code 被逻辑删除，不能再用
    expect(await codeRow(code)).toMatchObject({ deleted: 1 });
    const again = await exchange(code, { state: 'st-1' });
    expect([again.code, again.msg]).toEqual([1_002_022_000, 'code 不存在']);
  });

  it('没有 state 的授权码按空串存，换令牌时不带 state 通过；带了 state 报不匹配', async () => {
    const bearer = await login(await createAccount(tenantA));
    const code = await issueCode(bearer);
    expect(new URL(`${REDIRECT}?x=1`).searchParams.get('state')).toBeNull();
    expect(await codeRow(code)).toMatchObject({ state: '' });
    const ok = await exchange(code);
    expect(ok.code, ok.raw).toBe(0);

    const second = await issueCode(bearer);
    const mismatch = await exchange(second, { state: 'unexpected' });
    expect([mismatch.code, mismatch.msg]).toEqual([1_002_021_002, 'state 不匹配']);
  });

  it('redirect_uri、state、client_id、client_secret 不匹配的错误码；不匹配时授权码也已消费', async () => {
    const bearer = await login(await createAccount(tenantA));

    const stateCode = await issueCode(bearer, { state: 'abc' });
    const stateMismatch = await exchange(stateCode, { state: 'other' });
    expect([stateMismatch.code, stateMismatch.msg]).toEqual([1_002_021_002, 'state 不匹配']);
    expect(await codeRow(stateCode)).toMatchObject({ deleted: 1 });

    // 换 redirect_uri：两个都注册过，校验客户端通过，授权码里存的是另一个
    const uriCode = await issueCode(bearer, { state: 'abc' });
    const uriMismatch = await exchange(uriCode, { state: 'abc', redirect_uri: REDIRECT_2 });
    expect([uriMismatch.code, uriMismatch.msg]).toEqual([1_002_021_001, 'redirect_uri 不匹配']);

    // 客户端不匹配：授权码属于 client，用 otherClient 的凭据换
    const clientCode = await issueCode(bearer, { state: 'abc' });
    const clientMismatch = await exchange(clientCode, { state: 'abc' }, otherClient);
    expect([clientMismatch.code, clientMismatch.msg]).toEqual([1_002_021_000, 'client_id 不匹配']);

    // 未注册的 redirect_uri 在客户端校验时就拒绝（不前缀匹配），授权码不消费
    const evilCode = await issueCode(bearer, { state: 'abc' });
    const evil = await exchange(evilCode, { state: 'abc', redirect_uri: `${REDIRECT}/evil` });
    expect([evil.code, evil.msg]).toEqual([1_002_020_005, `无效 redirect_uri: ${REDIRECT}/evil`]);
    expect(await codeRow(evilCode)).toMatchObject({ deleted: 0 });

    // client_secret 错误：授权码同样不消费
    const secretCode = await issueCode(bearer, { state: 'abc' });
    const badSecret = await call('POST', '/system/oauth2/token', {
      basic: [client.id, 'wrong'],
      form: { grant_type: 'authorization_code', code: secretCode, redirect_uri: REDIRECT, state: 'abc' },
    });
    expect(badSecret.code).toBe(1_002_020_006);
    expect(badSecret.msg).toBe('无效 client_secret: {}');
    expect(await codeRow(secretCode)).toMatchObject({ deleted: 0 });
    expect((await exchange(secretCode, { state: 'abc' })).code).toBe(0);
  });

  it('授权码不存在、已过期（过期不删除）', async () => {
    const bearer = await login(await createAccount(tenantA));
    const missing = await exchange('0'.repeat(32));
    expect([missing.code, missing.msg]).toEqual([1_002_022_000, 'code 不存在']);
    const noCode = await call('POST', '/system/oauth2/token', {
      basic: basicOf(client),
      form: { grant_type: 'authorization_code', redirect_uri: REDIRECT },
    });
    expect(noCode.code).toBe(1_002_022_000);

    const code = await issueCode(bearer);
    await exec(db, "UPDATE system_oauth2_code SET expires_time = '2000-01-01 00:00:00' WHERE code = ?", [code]);
    const expired = await exchange(code);
    expect([expired.code, expired.msg]).toEqual([1_002_022_001, 'code 已过期']);
    expect(await codeRow(code)).toMatchObject({ deleted: 0 });
  });

  it('同一授权码并发兑换只有一个成功', async () => {
    const bearer = await login(await createAccount(tenantA));
    const code = await issueCode(bearer);
    const replies = await Promise.all(Array.from({ length: 5 }, () => exchange(code)));
    expect(replies.filter((reply) => reply.code === 0)).toHaveLength(1);
    for (const reply of replies.filter((item) => item.code !== 0)) {
      expect([reply.code, reply.msg]).toEqual([1_002_022_000, 'code 不存在']);
    }
  });
});

describe('授权码、批准按租户隔离', () => {
  it('别的租户兑换授权码报不存在，授权码不消费，签发租户仍能兑换', async () => {
    const account = await createAccount(tenantA);
    const code = await issueCode(await login(account));
    const tokens = () => rows('SELECT id FROM system_oauth2_access_token WHERE user_id = ? AND client_id = ?', [account.userId.toString(), client.id]);

    const foreign = await call('POST', '/system/oauth2/token', {
      tenant: tenantB,
      basic: basicOf(client),
      form: { grant_type: 'authorization_code', code, redirect_uri: REDIRECT },
    });
    expect([foreign.code, foreign.msg]).toEqual([1_002_022_000, 'code 不存在']);
    expect(await codeRow(code)).toMatchObject({ deleted: 0, updater: account.userId.toString() });
    expect(await tokens()).toHaveLength(0);

    const own = await exchange(code);
    expect(own.code, own.raw).toBe(0);
    expect(await tokens()).toHaveLength(1);
  });

  it('批准只对所在租户生效：别的租户的批准行不读、不改', async () => {
    const account = await createAccount(tenantA);
    const bearer = await login(account);
    // 同一用户、客户端、范围在租户 B 的批准行（Java 切换租户访问时会写出这样的行）
    const foreignId = await insertId(
      db,
      'INSERT INTO system_oauth2_approve (user_id, user_type, client_id, scope, approved, expires_time, tenant_id) VALUES (?, 2, ?, ?, ?, ?, ?)',
      [account.userId.toString(), client.id, 'user.write', true, '2099-01-01 00:00:00', tenantB.toString()],
    );
    const info = await call('GET', '/system/oauth2/authorize', { bearer, query: { clientId: client.id } });
    expect(asRecord(info.data).scopes).toContainEqual({ key: 'user.write', value: false });
    const auto = await authorize(bearer, { autoApprove: true, scope: '{"user.write":true}' });
    expect([auto.code, auto.data]).toEqual([0, null]);

    expect((await authorize(bearer, { autoApprove: false, scope: '{"user.write":false}' })).code).toBe(0);
    const found = await approveRows(account.userId, client.id);
    expect(found.map((item) => [String(item.tenant_id), item.approved])).toEqual([
      [tenantB.toString(), 1],
      [tenantA.toString(), 0],
    ]);
    expect(String(found[0]?.id)).toBe(foreignId.toString());
  });

  it('停用用户时只删除本租户的授权码', async () => {
    const operator = 9n;
    const target = await createAccount(tenantA);
    const code = await issueCode(await login(target));
    const foreignCode = suffix();
    await insertId(
      db,
      'INSERT INTO system_oauth2_code (user_id, user_type, code, client_id, expires_time, tenant_id) VALUES (?, 2, ?, ?, ?, ?)',
      [target.userId.toString(), foreignCode, client.id, '2099-01-01 00:00:00', tenantB.toString()],
    );
    await db.transaction((manager) => app.get(OAuth2TokenService).removeAdminUserTokens(manager, TenantScope.of(tenantA), [target.userId], operator));
    expect(await codeRow(code)).toMatchObject({ deleted: 1, updater: operator.toString() });
    expect(await codeRow(foreignCode)).toMatchObject({ deleted: 0 });
  });
});

describe('简化模式与授权入口校验', () => {
  it('response_type=token 返回带 fragment 的重定向（含附加信息），令牌带 scope', async () => {
    const account = await createAccount(tenantA);
    const bearer = await login(account);
    const reply = await authorize(bearer, { responseType: 'token', autoApprove: true, scope: '{"user.read":true}', state: 'st-2' });
    expect(reply.code, reply.raw).toBe(0);
    const url = new URL(String(reply.data));
    expect(`${url.origin}${url.pathname}`).toBe(REDIRECT);
    expect(url.search).toBe('');
    const fragment = new URLSearchParams(url.hash.slice(1));
    // Java HttpUtils#append：附加信息在模板里叫 extra_xxx，输出的参数名是成员名本身
    expect([...fragment.keys()]).toEqual(['access_token', 'token_type', 'state', 'expires_in', 'scope', 'tag', 'n']);
    expect(fragment.get('token_type')).toBe('bearer');
    expect(fragment.get('state')).toBe('st-2');
    expect(fragment.get('scope')).toBe('user.read');
    expect(fragment.get('tag')).toBe('x');
    expect(fragment.get('n')).toBe('1');
    expect(Number(fragment.get('expires_in'))).toBeGreaterThanOrEqual(1798);
    expect(Number(fragment.get('expires_in'))).toBeLessThanOrEqual(1800);

    const accessToken = fragment.get('access_token') ?? '';
    const access = await accessRow(accessToken);
    expect(access).toMatchObject({
      user_id: account.userId.toString(),
      client_id: client.id,
      scopes: '["user.read"]',
      creator: account.userId.toString(),
      deleted: 0,
    });
    const check = await call('POST', '/system/oauth2/check-token', { basic: basicOf(client), form: { token: accessToken } });
    expect(check.code).toBe(0);
    expect(asRecord(check.data).scopes).toEqual(['user.read']);
  });

  it('response_type 只允许 code、token；客户端不支持的授权方式、scope 超范围、redirect_uri 未注册', async () => {
    const bearer = await login(await createAccount(tenantA));
    const badType = await authorize(bearer, { responseType: 'id_token', autoApprove: true });
    expect([badType.code, badType.msg]).toEqual([400, 'response_type 参数值只允许 code 和 token']);

    // passwordOnlyClient 只支持 password：code、token 两种都不行
    for (const responseType of ['code', 'token']) {
      const reply = await authorize(bearer, { responseType, autoApprove: true, scope: '{"user.read":true}', using: passwordOnlyClient });
      expect([reply.code, reply.msg]).toEqual([1_002_020_003, '不支持该授权类型']);
    }
    const over = await authorize(bearer, { autoApprove: true, scope: '{"user.read":true,"admin":true}' });
    expect([over.code, over.msg]).toEqual([1_002_020_004, '授权范围过大']);
    const uri = await authorize(bearer, { autoApprove: true, scope: '{"user.read":true}', redirectUri: 'https://evil.example.com/cb' });
    expect([uri.code, uri.msg]).toEqual([1_002_020_005, '无效 redirect_uri: https://evil.example.com/cb']);

    const unknown = await authorize(bearer, { autoApprove: true, clientId: `nope-${tag}` });
    expect([unknown.code, unknown.msg]).toEqual([1_002_020_000, 'OAuth2 客户端不存在']);
    const disabled = await authorize(bearer, { autoApprove: true, using: disabledClient });
    expect([disabled.code, disabled.msg]).toEqual([1_002_020_002, 'OAuth2 客户端已禁用']);

    const missing = await call('POST', '/system/oauth2/authorize', {
      bearer,
      form: { response_type: 'code', client_id: client.id, redirect_uri: REDIRECT },
    });
    expect([missing.code, missing.msg]).toEqual([400, '请求参数缺失:auto_approve']);

    // 要求登录
    const anonymous = await call('GET', '/system/oauth2/authorize', { query: { clientId: client.id } });
    expect(anonymous.code).toBe(401);
  });
});

describe('密码、刷新、客户端模式', () => {
  it('password：带 scope 写 JSON 数组；scope 超范围、密码错误、缺少密码', async () => {
    const account = await createAccount(tenantA);
    const reply = await call('POST', '/system/oauth2/token', {
      basic: basicOf(client),
      form: { grant_type: 'password', username: account.username, password: account.password, scope: 'user.read user.write' },
    });
    expect(reply.code, reply.raw).toBe(0);
    const data = asRecord(reply.data);
    expect(data.scope).toBe('user.read user.write');
    const access = await accessRow(String(data.access_token));
    expect(access).toMatchObject({
      user_id: account.userId.toString(),
      user_type: 2,
      client_id: client.id,
      scopes: '["user.read","user.write"]',
      creator: null,
      updater: null,
      deleted: 0,
    });
    expect(await refreshRow(String(data.refresh_token))).toMatchObject({ scopes: '["user.read","user.write"]', creator: null });

    // client_id、client_secret 也可以用请求参数传
    const byParams = await call('POST', '/system/oauth2/token', {
      form: {
        grant_type: 'password',
        username: account.username,
        password: account.password,
        client_id: client.id,
        client_secret: client.secret,
      },
    });
    expect(byParams.code, byParams.raw).toBe(0);
    expect(asRecord(byParams.data).scope).toBe('');
    expect(await accessRow(String(asRecord(byParams.data).access_token))).toMatchObject({ scopes: '[]' });

    const over = await call('POST', '/system/oauth2/token', {
      basic: basicOf(client),
      form: { grant_type: 'password', username: account.username, password: account.password, scope: 'user.read admin' },
    });
    expect([over.code, over.msg]).toEqual([1_002_020_004, '授权范围过大']);

    const wrong = await call('POST', '/system/oauth2/token', {
      basic: basicOf(client),
      form: { grant_type: 'password', username: account.username, password: 'wrong-pass' },
    });
    expect([wrong.code, wrong.msg]).toEqual([1_002_000_000, '登录失败，账号密码不正确']);
    const nobody = await call('POST', '/system/oauth2/token', { basic: basicOf(client), form: { grant_type: 'password' } });
    expect([nobody.code, nobody.msg]).toEqual([1_002_000_000, '登录失败，账号密码不正确']);
    // 用户存在而没有传 password：Java BCryptPasswordEncoder#matches(null) 抛 IllegalArgumentException，系统异常 500
    const noPassword = await call('POST', '/system/oauth2/token', {
      basic: basicOf(client),
      form: { grant_type: 'password', username: account.username },
    });
    expect([noPassword.code, noPassword.msg]).toEqual([500, '系统异常']);
  });

  it('客户端凭据与授权类型校验：缺凭据 400、未知类型、implicit 不支持、密钥错误、客户端不支持该授权', async () => {
    const noBasic = await call('POST', '/system/oauth2/token', { form: { grant_type: 'client_credentials' } });
    expect([noBasic.code, noBasic.msg]).toEqual([400, 'client_id 或 client_secret 未正确传递']);
    const unknown = await call('POST', '/system/oauth2/token', { basic: basicOf(client), form: { grant_type: 'foo' } });
    expect([unknown.code, unknown.msg]).toEqual([400, '未知授权类型(foo)']);
    // 授权类型先于客户端校验
    const implicit = await call('POST', '/system/oauth2/token', { form: { grant_type: 'implicit' } });
    expect([implicit.code, implicit.msg]).toEqual([400, 'Token 接口不支持 implicit 授权模式']);
    const secret = await call('POST', '/system/oauth2/token', { basic: [client.id, 'bad'], form: { grant_type: 'client_credentials' } });
    expect([secret.code, secret.msg]).toEqual([1_002_020_006, '无效 client_secret: {}']);
    const notAllowed = await call('POST', '/system/oauth2/token', {
      basic: basicOf(passwordOnlyClient),
      form: { grant_type: 'client_credentials' },
    });
    expect([notAllowed.code, notAllowed.msg]).toEqual([1_002_020_003, '不支持该授权类型']);
    const disabled = await call('POST', '/system/oauth2/token', { basic: basicOf(disabledClient), form: { grant_type: 'client_credentials' } });
    expect([disabled.code, disabled.msg]).toEqual([1_002_020_002, 'OAuth2 客户端已禁用']);
    const missingType = await call('POST', '/system/oauth2/token', { basic: basicOf(client), form: {} });
    expect([missingType.code, missingType.msg]).toEqual([400, '请求参数缺失:grant_type']);
  });

  it('refresh_token：刷新令牌不变、访问令牌新签；客户端不一致、无效、过期', async () => {
    const account = await createAccount(tenantA);
    const first = await passwordToken(account, 'user.read');

    const refreshed = await call('POST', '/system/oauth2/token', {
      basic: basicOf(client),
      form: { grant_type: 'refresh_token', refresh_token: String(first.refresh_token) },
    });
    expect(refreshed.code, refreshed.raw).toBe(0);
    const data = asRecord(refreshed.data);
    expect(data.refresh_token).toBe(first.refresh_token);
    expect(data.access_token).not.toBe(first.access_token);
    expect(data.scope).toBe('user.read');
    expect(await accessRow(String(data.access_token))).toMatchObject({
      refresh_token: first.refresh_token,
      scopes: '["user.read"]',
      client_id: client.id,
      user_id: account.userId.toString(),
    });

    // 属于另一个客户端（Java OAuth2TokenServiceImpl#refreshAccessToken）
    const other = await call('POST', '/system/oauth2/token', {
      basic: basicOf(otherClient),
      form: { grant_type: 'refresh_token', refresh_token: String(first.refresh_token) },
    });
    expect([other.code, other.msg]).toEqual([400, '刷新令牌的客户端编号不正确']);
    const invalid = await call('POST', '/system/oauth2/token', {
      basic: basicOf(client),
      form: { grant_type: 'refresh_token', refresh_token: 'x'.repeat(32) },
    });
    expect([invalid.code, invalid.msg]).toEqual([400, '无效的刷新令牌']);
    const absent = await call('POST', '/system/oauth2/token', { basic: basicOf(client), form: { grant_type: 'refresh_token' } });
    expect([absent.code, absent.msg]).toEqual([400, '无效的刷新令牌']);

    await exec(db, "UPDATE system_oauth2_refresh_token SET expires_time = '2000-01-01 00:00:00' WHERE refresh_token = ?", [
      String(first.refresh_token),
    ]);
    const expired = await call('POST', '/system/oauth2/token', {
      basic: basicOf(client),
      form: { grant_type: 'refresh_token', refresh_token: String(first.refresh_token) },
    });
    expect([expired.code, expired.msg]).toEqual([401, '刷新令牌已过期']);
  });

  it('client_credentials：用户编号为 0 的令牌，用户接口按系统异常', async () => {
    const reply = await call('POST', '/system/oauth2/token', {
      basic: basicOf(client),
      form: { grant_type: 'client_credentials', scope: 'user.read' },
    });
    expect(reply.code, reply.raw).toBe(0);
    const data = asRecord(reply.data);
    expect(data.scope).toBe('user.read');
    expect(await accessRow(String(data.access_token))).toMatchObject({
      user_id: '0',
      user_type: 2,
      client_id: client.id,
      scopes: '["user.read"]',
      deleted: 0,
    });
    const check = await call('POST', '/system/oauth2/check-token', { basic: basicOf(client), form: { token: String(data.access_token) } });
    expect(check.code).toBe(0);
    expect(String(asRecord(check.data).user_id)).toBe('0');

    // Java：userService.getUser(0) 为 null，BeanUtils 取值抛 NullPointerException
    const info = await call('GET', '/system/oauth2/user/get', { bearer: String(data.access_token) });
    expect([info.code, info.msg]).toEqual([500, '系统异常']);
  });
});

describe('check-token 与撤销', () => {
  it('check-token 的响应形状；客户端密钥错误、令牌不存在、已过期；可用刷新令牌校验', async () => {
    const account = await createAccount(tenantA);
    const token = await passwordToken(account, 'user.read');
    const reply = await call('POST', '/system/oauth2/check-token', { basic: basicOf(client), form: { token: String(token.access_token) } });
    expect(reply.code, reply.raw).toBe(0);
    const data = asRecord(reply.data);
    expect(Object.keys(data)).toEqual(['user_id', 'user_type', 'tenant_id', 'client_id', 'scopes', 'access_token', 'exp']);
    expect(String(data.user_id)).toBe(account.userId.toString());
    expect(data.user_type).toBe(2);
    expect(String(data.tenant_id)).toBe(tenantA.toString());
    expect(data.client_id).toBe(client.id);
    expect(data.scopes).toEqual(['user.read']);
    expect(data.access_token).toBe(token.access_token);
    expect(Number(data.exp)).toBeGreaterThan(unixNow() + 1700);
    expect(Number(data.exp)).toBeLessThanOrEqual(unixNow() + 1801);

    const secret = await call('POST', '/system/oauth2/check-token', { basic: [client.id, 'bad'], form: { token: String(token.access_token) } });
    expect(secret.code).toBe(1_002_020_006);
    const missing = await call('POST', '/system/oauth2/check-token', { basic: basicOf(client), form: { token: '0'.repeat(32) } });
    expect([missing.code, missing.msg]).toEqual([401, '访问令牌不存在']);
    const noBasic = await call('POST', '/system/oauth2/check-token', { form: { token: String(token.access_token) } });
    expect([noBasic.code, noBasic.msg]).toEqual([400, 'client_id 或 client_secret 未正确传递']);

    // 访问令牌查不到时按未过期的刷新令牌查（Java getAccessToken 的兜底）
    const byRefresh = await call('POST', '/system/oauth2/check-token', { basic: basicOf(client), form: { token: String(token.refresh_token) } });
    expect(byRefresh.code, byRefresh.raw).toBe(0);
    expect(asRecord(byRefresh.data).access_token).toBe(token.refresh_token);

    await exec(db, "UPDATE system_oauth2_access_token SET expires_time = '2000-01-01 00:00:00' WHERE access_token = ?", [
      String(token.access_token),
    ]);
    const expired = await call('POST', '/system/oauth2/check-token', { basic: basicOf(client), form: { token: String(token.access_token) } });
    expect([expired.code, expired.msg]).toEqual([401, '访问令牌已过期']);
  });

  it('DELETE token：客户端不匹配为 false 且令牌仍有效；撤销后 check 返回 401，库里令牌组被逻辑删除', async () => {
    const account = await createAccount(tenantA);
    const token = await passwordToken(account, 'user.read');
    const accessToken = String(token.access_token);

    const wrongClient = await call('DELETE', '/system/oauth2/token', { basic: basicOf(otherClient), query: { token: accessToken } });
    expect([wrongClient.code, wrongClient.data]).toEqual([0, false]);
    const badSecret = await call('DELETE', '/system/oauth2/token', { basic: [client.id, 'bad'], query: { token: accessToken } });
    expect(badSecret.code).toBe(1_002_020_006);
    const noBasic = await call('DELETE', '/system/oauth2/token', { query: { token: accessToken } });
    expect([noBasic.code, noBasic.msg]).toEqual([400, 'client_id 或 client_secret 未正确传递']);
    expect((await call('POST', '/system/oauth2/check-token', { basic: basicOf(client), form: { token: accessToken } })).code).toBe(0);

    // 令牌属于租户 A：从租户 B 撤销不删除（家族约定登出只在令牌所属租户内进行）
    const crossTenant = await call('DELETE', '/system/oauth2/token', { tenant: tenantB, basic: basicOf(client), query: { token: accessToken } });
    expect([crossTenant.code, crossTenant.data]).toEqual([0, false]);
    expect(await accessRow(accessToken)).toMatchObject({ deleted: 0 });

    const revoked = await call('DELETE', '/system/oauth2/token', { basic: basicOf(client), query: { token: accessToken } });
    expect([revoked.code, revoked.data]).toEqual([0, true]);
    const after = await call('POST', '/system/oauth2/check-token', { basic: basicOf(client), form: { token: accessToken } });
    expect([after.code, after.msg]).toEqual([401, '访问令牌不存在']);
    expect(await accessRow(accessToken)).toMatchObject({ deleted: 1 });
    expect(await refreshRow(String(token.refresh_token))).toMatchObject({ deleted: 1 });
    expect(await resources.redis.exists(`oauth2_access_token:${accessToken}`)).toBe(0);

    const again = await call('DELETE', '/system/oauth2/token', { basic: basicOf(client), query: { token: accessToken } });
    expect([again.code, again.data]).toEqual([0, false]);
    const missing = await call('DELETE', '/system/oauth2/token', { basic: basicOf(client), query: { token: '0'.repeat(32) } });
    expect([missing.code, missing.data]).toEqual([0, false]);
    const noToken = await call('DELETE', '/system/oauth2/token', { basic: basicOf(client) });
    expect([noToken.code, noToken.msg]).toEqual([400, '请求参数缺失:token']);
  });
});

describe('批准记录', () => {
  it('手动批准写入、再更新同一行；全部拒绝时返回 access_denied 重定向', async () => {
    const account = await createAccount(tenantA);
    const bearer = await login(account);

    const approved = await authorize(bearer, { autoApprove: false, scope: '{"user.read":true,"user.write":false}', state: 's3' });
    expect(approved.code, approved.raw).toBe(0);
    const url = new URL(String(approved.data));
    expect(url.searchParams.get('state')).toBe('s3');
    // 只有批准的 scope 进授权码
    expect(await codeRow(url.searchParams.get('code') ?? '')).toMatchObject({ scopes: '["user.read"]' });

    const first = await approveRows(account.userId, client.id);
    expect(first.map((item) => [item.scope, item.approved])).toEqual([
      ['user.read', 1],
      ['user.write', 0],
    ]);
    for (const item of first) {
      expect(seconds(item.expires_time) - seconds(item.create_time)).toBeGreaterThanOrEqual(30 * 86_400 - 2);
      expect(seconds(item.expires_time) - seconds(item.create_time)).toBeLessThanOrEqual(30 * 86_400 + 2);
      expect(item).toMatchObject({ creator: account.userId.toString(), updater: account.userId.toString(), deleted: 0 });
    }

    // 改批准结果：更新同一行（不新增），过期时间重新计算
    await exec(db, "UPDATE system_oauth2_approve SET expires_time = '2030-01-01 00:00:00' WHERE user_id = ? AND client_id = ?", [
      account.userId.toString(),
      client.id,
    ]);
    const flipped = await authorize(bearer, { autoApprove: false, scope: '{"user.read":false,"user.write":true}' });
    expect(flipped.code).toBe(0);
    const second = await approveRows(account.userId, client.id);
    expect(second.map((item) => [item.id, item.scope, item.approved])).toEqual([
      [first[0]?.id, 'user.read', 0],
      [first[1]?.id, 'user.write', 1],
    ]);
    for (const item of second) {
      expect(seconds(item.expires_time) - seconds(item.update_time)).toBeGreaterThanOrEqual(30 * 86_400 - 2);
      expect(seconds(item.expires_time) - seconds(item.update_time)).toBeLessThanOrEqual(30 * 86_400 + 2);
    }

    // 一个都没同意：拒绝，code 授权返回查询串、token 授权返回 fragment
    const deniedCode = await authorize(bearer, { autoApprove: false, scope: '{"user.read":false}', state: 's4' });
    expect(deniedCode.code).toBe(0);
    const codeUrl = new URL(String(deniedCode.data));
    expect(codeUrl.search).toBe('?error=access_denied&error_description=User%20denied%20access&state=s4');
    const deniedToken = await authorize(bearer, { responseType: 'token', autoApprove: false, scope: '{"user.write":false}', state: 's5' });
    const tokenUrl = new URL(String(deniedToken.data));
    expect(tokenUrl.search).toBe('');
    expect(tokenUrl.hash).toBe('#error=access_denied&error_description=User%20denied%20access&state=s5');
  });

  it('自动授权：不在客户端自动授权范围且未批准时 data 为 null；批准后通过；过期的批准不算', async () => {
    const account = await createAccount(tenantA);
    const bearer = await login(account);

    const none = await authorize(bearer, { autoApprove: true, scope: '{"user.write":true}' });
    expect([none.code, none.data]).toEqual([0, null]);
    expect(await approveRows(account.userId, client.id)).toHaveLength(0);

    const manual = await authorize(bearer, { autoApprove: false, scope: '{"user.write":true}' });
    expect(manual.code).toBe(0);
    const auto = await authorize(bearer, { autoApprove: true, scope: '{"user.write":true}' });
    expect(auto.code, auto.raw).toBe(0);
    expect(new URL(String(auto.data)).searchParams.get('code')).toMatch(/^[0-9a-f]{32}$/);

    await exec(db, "UPDATE system_oauth2_approve SET expires_time = '2000-01-01 00:00:00' WHERE user_id = ? AND client_id = ?", [
      account.userId.toString(),
      client.id,
    ]);
    const expired = await authorize(bearer, { autoApprove: true, scope: '{"user.write":true}' });
    expect([expired.code, expired.data]).toEqual([0, null]);
    const info = await call('GET', '/system/oauth2/authorize', { bearer, query: { clientId: client.id } });
    expect(asRecord(info.data).scopes).toEqual([
      { key: 'user.read', value: false },
      { key: 'user.write', value: false },
      { key: 'profile', value: false },
    ]);

    // 没有请求任何 scope：自动授权恒通过，授权码的 scopes 为空数组
    const empty = await authorize(bearer, { autoApprove: true });
    expect(empty.code, empty.raw).toBe(0);
    expect(await codeRow(new URL(String(empty.data)).searchParams.get('code') ?? '')).toMatchObject({ scopes: '[]' });
    const manualEmpty = await authorize(bearer, { autoApprove: false, scope: '{}' });
    expect(manualEmpty.code, manualEmpty.raw).toBe(0);
  });

  it('scope 参数不是合法的布尔对象时按系统异常，批准整体回滚', async () => {
    const account = await createAccount(tenantA);
    const bearer = await login(account);
    for (const scope of ['not-json', '[1]', '{"user.read":"yes"}']) {
      const reply = await authorize(bearer, { autoApprove: false, scope });
      expect([reply.code, reply.msg]).toEqual([500, '系统异常']);
    }
    // 第一项合法、第二项不是布尔：第一项的写入随事务回滚
    const partial = await authorize(bearer, { autoApprove: false, scope: '{"user.read":true,"user.write":1}' });
    expect(partial.code).toBe(500);
    expect(await approveRows(account.userId, client.id)).toHaveLength(0);
  });
});

describe('用户接口（scope 控制）', () => {
  it('没有 user.read、user.write 范围时 403；校验先于 scope 判定', async () => {
    const account = await createAccount(tenantA);
    const bearer = await login(account);
    const get = await call('GET', '/system/oauth2/user/get', { bearer });
    expect([get.code, get.msg]).toEqual([403, '没有该操作权限']);
    const update = await call('PUT', '/system/oauth2/user/update', { bearer, json: { nickname: '新昵称' } });
    expect([update.code, update.msg]).toEqual([403, '没有该操作权限']);

    // 只有 user.read 的令牌不能写
    const readOnly = String((await passwordToken(account, 'user.read')).access_token);
    expect((await call('GET', '/system/oauth2/user/get', { bearer: readOnly })).code).toBe(0);
    const denied = await call('PUT', '/system/oauth2/user/update', { bearer: readOnly, json: { nickname: '新昵称' } });
    expect([denied.code, denied.msg]).toEqual([403, '没有该操作权限']);
    // 参数校验在 scope 判定之前
    const invalid = await call('PUT', '/system/oauth2/user/update', { bearer: readOnly, json: { nickname: 'x'.repeat(31) } });
    expect(invalid.code).toBe(400);
    expect(invalid.msg).toContain('用户昵称长度不能超过 30 个字符');

    const anonymous = await call('GET', '/system/oauth2/user/get');
    expect(anonymous.code).toBe(401);
  });

  it('有 user.read 时读到基本信息、部门与岗位；有 user.write 时更新，头像不动', async () => {
    const account = await createAccount(tenantA);
    const deptId = await insertId(db, 'INSERT INTO system_dept (name, parent_id, sort, status, tenant_id) VALUES (?, 0, 1, 0, ?)', [
      `部门-${tag}`,
      tenantA.toString(),
    ]);
    const postA = await insertId(db, 'INSERT INTO system_post (code, name, sort, status, tenant_id) VALUES (?, ?, 1, 0, ?)', [
      `pa-${suffix()}`,
      `岗位甲-${tag}`,
      tenantA.toString(),
    ]);
    const postB = await insertId(db, 'INSERT INTO system_post (code, name, sort, status, tenant_id) VALUES (?, ?, 2, 0, ?)', [
      `pb-${suffix()}`,
      `岗位乙-${tag}`,
      tenantA.toString(),
    ]);
    const mobile = `1${String(Math.floor(Math.random() * 1e10)).padStart(10, '0')}`;
    await exec(db, 'UPDATE system_users SET dept_id = ?, post_ids = ?, email = ?, mobile = ?, sex = 1, avatar = ? WHERE id = ?', [
      deptId.toString(),
      `[${postA},${postB}]`,
      `${account.username}@iocoder.cn`,
      mobile,
      'https://app.example.com/avatar.png',
      account.userId.toString(),
    ]);

    await grantAllData(tenantA, account.userId);
    const token = String((await passwordToken(account, 'user.read user.write')).access_token);
    const got = await call('GET', '/system/oauth2/user/get', { bearer: token });
    expect(got.code, got.raw).toBe(0);
    const data = asRecord(got.data);
    expect(Object.keys(data)).toEqual(['id', 'username', 'nickname', 'email', 'mobile', 'sex', 'avatar', 'dept', 'posts']);
    expect(String(data.id)).toBe(account.userId.toString());
    expect(data).toMatchObject({
      username: account.username,
      nickname: `昵称${account.username}`,
      email: `${account.username}@iocoder.cn`,
      mobile,
      sex: 1,
      avatar: 'https://app.example.com/avatar.png',
    });
    const dept = asRecord(data.dept);
    expect(Object.keys(dept)).toEqual(['id', 'name']);
    expect([String(dept.id), dept.name]).toEqual([deptId.toString(), `部门-${tag}`]);
    expect((data.posts as Array<Record<string, unknown>>).map((post) => [String(post.id), post.name])).toEqual([
      [postA.toString(), `岗位甲-${tag}`],
      [postB.toString(), `岗位乙-${tag}`],
    ]);

    const newMobile = `1${String(Math.floor(Math.random() * 1e10)).padStart(10, '0')}`;
    const updated = await call('PUT', '/system/oauth2/user/update', {
      bearer: token,
      json: { nickname: '新昵称', email: 'new@iocoder.cn', mobile: newMobile, sex: 2 },
    });
    expect([updated.code, updated.data]).toEqual([0, true]);
    const row = await one('SELECT nickname, email, mobile, sex, avatar, updater FROM system_users WHERE id = ?', [account.userId.toString()]);
    expect(row).toMatchObject({
      nickname: '新昵称',
      email: 'new@iocoder.cn',
      mobile: newMobile,
      sex: 2,
      avatar: 'https://app.example.com/avatar.png',
      updater: account.userId.toString(),
    });
    const reread = await call('GET', '/system/oauth2/user/get', { bearer: token });
    expect(asRecord(reread.data)).toMatchObject({ nickname: '新昵称', email: 'new@iocoder.cn', mobile: newMobile, sex: 2 });
  });

  it('没有岗位、部门不在本租户时对应字段为 null；更新的校验文案与唯一性', async () => {
    const account = await createAccount(tenantA);
    const other = await createAccount(tenantA);
    await grantAllData(tenantA, account.userId);
    // createUser 的部门 103 属于初始租户，本租户查不到
    const token = String((await passwordToken(account, 'user.read user.write')).access_token);
    const got = await call('GET', '/system/oauth2/user/get', { bearer: token });
    expect(got.code, got.raw).toBe(0);
    expect(asRecord(got.data).dept).toBeNull();
    expect(asRecord(got.data).posts).toBeNull();

    const cases: Array<[Record<string, unknown>, string]> = [
      [{ nickname: 'x'.repeat(31) }, '用户昵称长度不能超过 30 个字符'],
      [{ email: 'abc' }, '邮箱格式不正确'],
      [{ email: `${'a'.repeat(50)}@b.cn` }, '邮箱长度不能超过 50 个字符'],
      [{ mobile: '123' }, '手机号长度必须 11 位'],
    ];
    for (const [json, message] of cases) {
      const reply = await call('PUT', '/system/oauth2/user/update', { bearer: token, json });
      expect(reply.code, reply.raw).toBe(400);
      expect(reply.msg).toContain(message);
    }

    const taken = `1${String(Math.floor(Math.random() * 1e10)).padStart(10, '0')}`;
    await exec(db, 'UPDATE system_users SET mobile = ?, email = ? WHERE id = ?', [taken, `${other.username}@iocoder.cn`, other.userId.toString()]);
    const mobile = await call('PUT', '/system/oauth2/user/update', { bearer: token, json: { mobile: taken } });
    expect([mobile.code, mobile.msg]).toEqual([1_002_003_001, '手机号已经存在']);
    const email = await call('PUT', '/system/oauth2/user/update', { bearer: token, json: { email: `${other.username}@iocoder.cn` } });
    expect([email.code, email.msg]).toEqual([1_002_003_002, '邮箱已经存在']);
  });
});
