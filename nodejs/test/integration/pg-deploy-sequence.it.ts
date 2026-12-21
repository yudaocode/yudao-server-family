/**
 * PostgreSQL 部署步骤 scripts/postgresql-after-import.sql 在独立库上的真库验证（nodejs/AGENTS.md 第 6 节「PostgreSQL 部署」）。
 *
 * 在本轮 PostgreSQL 服务器上新建一个库，用仓库根 sql/postgresql/ruoyi-vue-pro.sql 原样导入（不改写），再建两个账号：
 * - 应用账号：只有 schema 的 USAGE、全部表的 SELECT/INSERT/UPDATE/DELETE、全部序列的 USAGE，服务的 TenantAdminService、
 *   OAuth2TokenService 用它连库（Redis 用本轮 Redis 的单独编号库，结束时清空）；
 * - 部署账号：schema 的 USAGE、全部表的 SELECT、两条序列的 SELECT 与 UPDATE，执行部署脚本。
 *
 * 按顺序验证：原样导入后首次创建租户撞种子角色并整体回滚、序列照样前移；应用账号执行脚本被拒、序列不变；部署账号执行后
 * 首次创建租户与首次签发令牌的编号；再执行不改；接续 Java 按同一序列写入的数据（含回退给 Java 后 Java 接着写）；已用编号
 * 越过序列（只导数据不带序列状态）时首次写入撞主键、事务回滚，执行脚本后接着写；部署账号受行级安全限制、看不到高位编号时
 * 报错退出、两条序列都不改（对照 test/多语言/5cf1aca 的 Rust、.NET 离线实跑：那两份脚本照样成功），令牌序列缺 UPDATE 时
 * 租户序列也不前移，补齐后重复执行。
 */
import { randomBytes } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

import pg from 'pg';
import type { DataSource } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { createDataSource } from '../../src/framework/db/database.js';
import { ServiceException } from '../../src/framework/common/exception/service-exception.js';
import type { OperateLogRequest } from '../../src/framework/operatelog/operate-log.js';
import { connectRedis, type RedisClient } from '../../src/framework/redis/redis.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { ConfigApi } from '../../src/infra/api/config.api.js';
import { ConfigRepository } from '../../src/infra/config/config.repository.js';
import { ConfigService } from '../../src/infra/config/config.service.js';
import { DeptRepository } from '../../src/system/dept/dept.repository.js';
import { DeptService } from '../../src/system/dept/dept.service.js';
import { DictRepository } from '../../src/system/dict/dict.repository.js';
import { DictService } from '../../src/system/dict/dict.service.js';
import { OperateLogService } from '../../src/system/logger/operate-log.service.js';
import { OAuth2ClientRepository } from '../../src/system/oauth2/oauth2-client.repository.js';
import { OAuth2ClientService } from '../../src/system/oauth2/oauth2-client.service.js';
import { OAuth2TokenRepository } from '../../src/system/oauth2/oauth2-token.repository.js';
import { OAuth2TokenService } from '../../src/system/oauth2/oauth2-token.service.js';
import { PermissionRepository } from '../../src/system/grant/permission.repository.js';
import { PermissionService } from '../../src/system/grant/permission.service.js';
import { RoleRepository } from '../../src/system/role/role.repository.js';
import { RoleService } from '../../src/system/role/role.service.js';
import { PostRepository } from '../../src/system/post/post.repository.js';
import { PostService } from '../../src/system/post/post.service.js';
import { TenantAdminRepository } from '../../src/system/tenant/tenant-admin.repository.js';
import { TenantAdminService } from '../../src/system/tenant/tenant-admin.service.js';
import { TenantSaveReqVO } from '../../src/system/tenant/tenant.dto.js';
import { TenantRepository } from '../../src/system/tenant/tenant.repository.js';
import { AdminUserRepository } from '../../src/system/user/admin-user.repository.js';
import { AdminUserService } from '../../src/system/user/admin-user.service.js';
import { UserRepository } from '../../src/system/user/user.repository.js';
import { UserService } from '../../src/system/user/user.service.js';
import { clock, isPostgres, suffix } from './support.js';

const ROOT_SQL = fileURLToPath(new URL('../../../sql/postgresql/ruoyi-vue-pro.sql', import.meta.url));
const DEPLOY_SQL = fileURLToPath(new URL('../../scripts/postgresql-after-import.sql', import.meta.url));
/** 本轮 Redis 里给本文件单独用的编号库，其它用例都在 0 号库 */
const REDIS_DB = 7;
const TENANT_SEQ = 'system_tenant_seq';
const TOKEN_SEQ = 'system_oauth2_access_token_seq';
const REFRESH_SEQ = 'system_oauth2_refresh_token_seq';

const op: OperateLogRequest = { userId: 1n, userType: 2, method: 'POST', url: '/admin-api/system/tenant/create', userIp: '127.0.0.1', userAgent: 'it' };

interface SeqState {
  lastValue: bigint;
  isCalled: boolean;
  /** 下一次 nextval 的值 */
  next: bigint;
}

const tag = suffix();
const appRole = `it_app_${tag}`;
const deployRole = `it_deploy_${tag}`;
const appPassword = randomBytes(12).toString('hex');
const deployPassword = randomBytes(12).toString('hex');
let databaseName = '';
let server: pg.Client;
/** 新库上的超级用户连接：导入、授权与模拟 Java 写入 */
let owner: pg.Client;
let app: DataSource;
let redis: RedisClient;
let tenants: TenantAdminService;
let tokens: OAuth2TokenService;

function testUrl(): URL {
  return new URL(process.env.YUDAO_TEST_DATABASE_URL ?? '');
}

function clientOf(database: string, user?: string, password?: string): pg.Client {
  const url = testUrl();
  return new pg.Client({
    host: url.hostname,
    port: Number(url.port),
    user: user ?? decodeURIComponent(url.username),
    password: password ?? decodeURIComponent(url.password),
    database,
  });
}

function ident(name: string): string {
  return `"${name.replace(/"/g, '""')}"`;
}

async function seq(name: string): Promise<SeqState> {
  const { rows } = await owner.query<{ last_value: string; is_called: boolean }>(`SELECT last_value, is_called FROM ${name}`);
  const lastValue = BigInt(rows[0].last_value);
  return { lastValue, isCalled: rows[0].is_called, next: rows[0].is_called ? lastValue + 1n : lastValue };
}

async function scalar(sql: string, parameters: unknown[] = []): Promise<bigint> {
  const { rows } = await owner.query<{ v: string }>(sql, parameters);
  return BigInt(rows[0].v);
}

/**
 * 以指定账号执行部署脚本（同 psql -f：一次发出全部语句），返回 NOTICE 文本；失败时抛出数据库错误。searchPath 给出时
 * 先在会话里设置 search_path（模拟部署账号的搜索路径没有指向导入的 schema）。
 */
async function runDeploy(user: string, password: string, searchPath?: string): Promise<string[]> {
  const client = clientOf(databaseName, user, password);
  const notices: string[] = [];
  client.on('notice', (notice) => notices.push(notice.message ?? ''));
  await client.connect();
  try {
    if (searchPath !== undefined) {
      await client.query(`SET search_path TO ${searchPath}`);
    }
    await client.query(await readFile(DEPLOY_SQL, 'utf8'));
  } finally {
    await client.end();
  }
  return notices;
}

async function failureOf(action: Promise<unknown>): Promise<string> {
  try {
    await action;
    return 'ok';
  } catch (error) {
    if (error instanceof ServiceException) {
      return `${error.code}:${error.message}`;
    }
    const code = (error as { code?: unknown }).code;
    const constraint = (error as { constraint?: unknown }).constraint;
    if (typeof code === 'string') {
      return `sqlstate ${code}${typeof constraint === 'string' ? ` ${constraint}` : ''}`;
    }
    throw error;
  }
}

function tenantReq(name: string, username: string): TenantSaveReqVO {
  return Object.assign(new TenantSaveReqVO(), {
    id: null,
    name,
    contactName: '部署验证',
    contactMobile: null,
    status: 0,
    websites: null,
    packageId: 111n,
    expireTime: new Date(Date.UTC(2099, 0, 1)),
    accountCount: 5,
    username,
    password: 'pass1234',
  });
}

/** 创建租户失败后该租户、管理员账号都不存在；租户管理员角色的数量不变（种子在 167～172 已有） */
async function expectNothingLeft(name: string, username: string, rolesBefore: bigint): Promise<void> {
  expect(await scalar('SELECT COUNT(*) AS v FROM system_tenant WHERE name = $1', [name])).toBe(0n);
  expect(await scalar('SELECT COUNT(*) AS v FROM system_users WHERE username = $1', [username])).toBe(0n);
  expect(await scalar("SELECT COUNT(*) AS v FROM system_role WHERE code = 'tenant_admin'")).toBe(rolesBefore);
}

/** Java 侧的写入：主键取 nextval（TenantDO 的 @KeySequence("system_tenant_seq")），不经本服务 */
async function javaTenant(name: string): Promise<bigint> {
  return scalar(
    'INSERT INTO system_tenant (id, name, contact_name, status, websites, package_id, expire_time, account_count, creator, updater) ' +
      `VALUES (nextval('${TENANT_SEQ}'), $1, 'java', 0, '', 111, '2099-01-01 00:00:00', 5, '1', '1') RETURNING id AS v`,
    [name],
  );
}

/** Java 侧签发一组令牌：OAuth2RefreshTokenDO、OAuth2AccessTokenDO 都标 @KeySequence("system_oauth2_access_token_seq") */
async function javaTokens(tenantId: bigint, userId: bigint): Promise<{ refresh: bigint; access: bigint }> {
  const token = randomBytes(16).toString('hex');
  const refresh = await scalar(
    'INSERT INTO system_oauth2_refresh_token (id, user_id, refresh_token, user_type, client_id, expires_time, tenant_id) ' +
      `VALUES (nextval('${TOKEN_SEQ}'), $1, $2, 2, 'default', '2099-01-01 00:00:00', $3) RETURNING id AS v`,
    [userId.toString(), token, tenantId.toString()],
  );
  const access = await scalar(
    'INSERT INTO system_oauth2_access_token (id, user_id, user_type, user_info, access_token, refresh_token, client_id, expires_time, tenant_id) ' +
      `VALUES (nextval('${TOKEN_SEQ}'), $1, 2, '{}', $2, $3, 'default', '2099-01-01 00:00:00', $4) RETURNING id AS v`,
    [userId.toString(), randomBytes(16).toString('hex'), token, tenantId.toString()],
  );
  return { refresh, access };
}

async function refreshIdOf(refreshToken: string): Promise<bigint> {
  return scalar('SELECT id AS v FROM system_oauth2_refresh_token WHERE refresh_token = $1', [refreshToken]);
}

async function adminOf(tenantId: bigint): Promise<bigint> {
  return scalar('SELECT contact_user_id AS v FROM system_tenant WHERE id = $1', [tenantId.toString()]);
}

describe.skipIf(!isPostgres())('PostgreSQL 部署脚本 postgresql-after-import.sql（独立库、应用账号与部署账号）', () => {
  beforeAll(async () => {
    const url = testUrl();
    databaseName = `${decodeURIComponent(url.pathname.slice(1))}_deploy_${tag}`;
    server = clientOf(decodeURIComponent(url.pathname.slice(1)));
    await server.connect();
    await server.query(`CREATE DATABASE ${ident(databaseName)}`);
    await server.query(`CREATE ROLE ${ident(appRole)} LOGIN PASSWORD '${appPassword}'`);
    await server.query(`CREATE ROLE ${ident(deployRole)} LOGIN PASSWORD '${deployPassword}'`);

    owner = clientOf(databaseName);
    await owner.connect();
    await owner.query(await readFile(ROOT_SQL, 'utf8'));
    // 应用账号：服务运行所需的最小权限
    await owner.query(`GRANT CONNECT ON DATABASE ${ident(databaseName)} TO ${ident(appRole)}, ${ident(deployRole)}`);
    await owner.query(`GRANT USAGE ON SCHEMA public TO ${ident(appRole)}, ${ident(deployRole)}`);
    await owner.query(`GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO ${ident(appRole)}`);
    await owner.query(`GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO ${ident(appRole)}`);
    // 部署账号：读表、读改两条序列
    await owner.query(`GRANT SELECT ON ALL TABLES IN SCHEMA public TO ${ident(deployRole)}`);
    await owner.query(`GRANT SELECT, UPDATE ON SEQUENCE ${TENANT_SEQ}, ${TOKEN_SEQ} TO ${ident(deployRole)}`);

    const appUrl = new URL(url.toString());
    appUrl.username = appRole;
    appUrl.password = appPassword;
    appUrl.pathname = `/${databaseName}`;
    app = await createDataSource({ url: appUrl.toString(), poolSize: 4 });
    const redisUrl = new URL(process.env.YUDAO_TEST_REDIS_URL ?? '');
    redisUrl.pathname = `/${REDIS_DB}`;
    redis = await connectRedis(redisUrl.toString(), () => undefined);
    await redis.flushDb();

    const depts = new DeptService(app, new DeptRepository(), clock);
    const permissions = new PermissionService(app, new PermissionRepository(), depts, new UserRepository(), clock);
    const logs = new OperateLogService(app, clock);
    const roles = new RoleService(app, new RoleRepository(), permissions, logs, clock);
    const userService = new UserService(app, clock, new UserRepository());
    tokens = new OAuth2TokenService(app, redis, userService, new OAuth2ClientService(app, new OAuth2ClientRepository(), clock), new OAuth2TokenRepository(clock));
    const users = new AdminUserService(
      app,
      clock,
      new AdminUserRepository(),
      new TenantRepository(clock),
      depts,
      new PostService(app, new PostRepository(), clock),
      permissions,
      roles,
      new DictService(app, new DictRepository(), clock),
      logs,
      tokens,
      userService,
      new ConfigApi(new ConfigService(app, new ConfigRepository(), clock)),
    );
    tenants = new TenantAdminService(app, new TenantAdminRepository(), roles, permissions, users, logs, clock);
  }, 180_000);

  afterAll(async () => {
    await redis?.flushDb().catch(() => undefined);
    await redis?.close();
    await app?.destroy();
    await owner?.end();
    if (server !== undefined) {
      await server.query(`DROP DATABASE IF EXISTS ${ident(databaseName)} WITH (FORCE)`);
      await server.query(`DROP ROLE IF EXISTS ${ident(appRole)}`);
      await server.query(`DROP ROLE IF EXISTS ${ident(deployRole)}`);
      await server.end();
    }
  }, 60_000);

  it('原样导入：租户序列下一个值 167，而种子角色已用到租户编号 172；令牌表为空、序列从 1 开始', async () => {
    expect(await seq(TENANT_SEQ)).toMatchObject({ next: 167n, isCalled: false });
    expect(await scalar('SELECT MAX(id) AS v FROM system_tenant')).toBe(166n);
    expect(await scalar('SELECT MAX(tenant_id) AS v FROM system_role')).toBe(172n);
    expect(await scalar("SELECT COUNT(*) AS v FROM system_role WHERE code = 'tenant_admin' AND tenant_id BETWEEN 167 AND 172")).toBe(6n);
    expect(await seq(TOKEN_SEQ)).toMatchObject({ next: 1n, isCalled: false });
    expect(await scalar('SELECT COUNT(*) AS v FROM system_oauth2_access_token')).toBe(0n);
    expect(await scalar('SELECT COUNT(*) AS v FROM system_oauth2_refresh_token')).toBe(0n);
  });

  it('未执行部署脚本：首次创建租户取到 167，报 1_002_002_001 并整体回滚，序列照样前移到 168', async () => {
    const rolesBefore = await scalar("SELECT COUNT(*) AS v FROM system_role WHERE code = 'tenant_admin'");
    const name = `deploy-raw-${tag}`;
    const username = `raw${tag}`;
    expect(await failureOf(tenants.createTenant(op, tenantReq(name, username)))).toBe('1002002001:已经存在名为【租户管理员】的角色');
    await expectNothingLeft(name, username, rolesBefore);
    expect((await seq(TENANT_SEQ)).next).toBe(168n);
  });

  it('应用账号执行部署脚本：缺少序列的 SELECT、UPDATE 被拒，序列不变', async () => {
    const before = await seq(TENANT_SEQ);
    const tokenBefore = await seq(TOKEN_SEQ);
    await expect(runDeploy(appRole, appPassword)).rejects.toThrow(
      '当前账号对序列 system_tenant_seq、system_oauth2_access_token_seq 缺少 SELECT 或 UPDATE 权限（setval 要 UPDATE），没有改任何序列',
    );
    expect(await seq(TENANT_SEQ)).toEqual(before);
    expect(await seq(TOKEN_SEQ)).toEqual(tokenBefore);
  });

  it('search_path 没有指向导入的 schema（第一个是空的业务外 schema）：报错退出，不按搜索路径去后面的 schema 改序列', async () => {
    const other = `it_other_${tag}`;
    await owner.query(`CREATE SCHEMA ${ident(other)}`);
    await owner.query(`GRANT USAGE ON SCHEMA ${ident(other)} TO ${ident(deployRole)}`);
    const before = await seq(TENANT_SEQ);
    const tokenBefore = await seq(TOKEN_SEQ);
    try {
      await expect(runDeploy(deployRole, deployPassword, `${ident(other)}, public`)).rejects.toThrow(
        `current_schema()（${other}）里没有 system_tenant、system_oauth2_access_token、system_oauth2_refresh_token、system_tenant_seq、system_oauth2_access_token_seq：search_path 没有指向导入的业务 schema，没有改任何序列`,
      );
      // 业务 schema 里只有同名的一张表时同样拒绝（序列仍在 public），按缺少的对象逐一列出
      await owner.query(`CREATE TABLE ${ident(other)}.system_tenant (id bigint)`);
      await expect(runDeploy(deployRole, deployPassword, `${ident(other)}, public`)).rejects.toThrow(
        `current_schema()（${other}）里没有 system_oauth2_access_token、system_oauth2_refresh_token、system_tenant_seq、system_oauth2_access_token_seq：`,
      );
    } finally {
      await owner.query(`DROP SCHEMA ${ident(other)} CASCADE`);
    }
    expect(await seq(TENANT_SEQ)).toEqual(before);
    expect(await seq(TOKEN_SEQ)).toEqual(tokenBefore);
  });

  it('租户分区在业务 schema、根表在其它 schema 时停止，不能漏扫分区里的高位编号', async () => {
    const other = ident(`it_other_${tag}`);
    const before = await seq(TENANT_SEQ);
    const tokenBefore = await seq(TOKEN_SEQ);
    await owner.query(`CREATE SCHEMA ${other}`);
    try {
      await owner.query(`CREATE TABLE ${other}.parent (tenant_id bigint) PARTITION BY RANGE (tenant_id)`);
      await owner.query(`CREATE TABLE public.it_part PARTITION OF ${other}.parent DEFAULT`);
      await owner.query('INSERT INTO public.it_part VALUES (912345)');
      await expect(runDeploy(deployRole, deployPassword)).rejects.toThrow('分区 public.it_part 的根表位于其它 schema');
      expect(await seq(TENANT_SEQ)).toEqual(before);
      expect(await seq(TOKEN_SEQ)).toEqual(tokenBefore);
    } finally {
      await owner.query(`DROP SCHEMA ${other} CASCADE`);
    }
  });

  it('部署账号执行：租户序列推到 172（下一个 173），令牌序列未落后不改；再执行不改', async () => {
    const notices = await runDeploy(deployRole, deployPassword);
    expect(notices).toEqual(['system_tenant_seq next=173 used=172', 'system_oauth2_access_token_seq next=1 used=0']);
    const tenantAfter = await seq(TENANT_SEQ);
    const tokenAfter = await seq(TOKEN_SEQ);
    expect(tenantAfter).toEqual({ lastValue: 172n, isCalled: true, next: 173n });
    expect(tokenAfter).toEqual({ lastValue: 1n, isCalled: false, next: 1n });

    expect(await runDeploy(deployRole, deployPassword)).toEqual(notices);
    expect(await seq(TENANT_SEQ)).toEqual(tenantAfter);
    expect(await seq(TOKEN_SEQ)).toEqual(tokenAfter);
  });

  it('部署后首次写入：创建租户取 173；首次签发令牌，刷新令牌与访问令牌依次取共用序列的 1、2', async () => {
    const tenantId = await tenants.createTenant(op, tenantReq(`deploy-first-${tag}`, `first${tag}`));
    expect(tenantId).toBe(173n);
    expect(await scalar("SELECT COUNT(*) AS v FROM system_role WHERE tenant_id = 173 AND code = 'tenant_admin'")).toBe(1n);
    const userId = await adminOf(tenantId);
    const refreshSeqBefore = await seq(REFRESH_SEQ);

    const created = await tokens.createAccessToken(TenantScope.of(tenantId), userId, 2, 'default', null);
    expect(await refreshIdOf(created.refreshToken)).toBe(1n);
    expect(created.id).toBe(2n);
    expect(await seq(TOKEN_SEQ)).toMatchObject({ lastValue: 2n, isCalled: true });
    expect(await seq(REFRESH_SEQ)).toEqual(refreshSeqBefore);
  });

  it('接续 Java 按同一序列写入的数据：本服务接着往后取；回退给 Java 后 Java 也接着取，脚本不改', async () => {
    const javaTenantId = await javaTenant(`deploy-java-${tag}`);
    expect(javaTenantId).toBe(174n);
    const java = await javaTokens(javaTenantId, 1n);
    expect(java).toEqual({ refresh: 3n, access: 4n });

    const nodeTenant = await tenants.createTenant(op, tenantReq(`deploy-after-java-${tag}`, `aj${tag}`));
    expect(nodeTenant).toBe(175n);
    const created = await tokens.createAccessToken(TenantScope.of(nodeTenant), await adminOf(nodeTenant), 2, 'default', null);
    expect([await refreshIdOf(created.refreshToken), created.id]).toEqual([5n, 6n]);

    // 回退给 Java：同一序列上接着取，不撞本服务写过的编号
    expect(await javaTenant(`deploy-back-${tag}`)).toBe(176n);
    expect(await javaTokens(javaTenantId, 1n)).toEqual({ refresh: 7n, access: 8n });

    const tenantBefore = await seq(TENANT_SEQ);
    const tokenBefore = await seq(TOKEN_SEQ);
    expect(await runDeploy(deployRole, deployPassword)).toEqual([
      'system_tenant_seq next=177 used=176',
      'system_oauth2_access_token_seq next=9 used=8',
    ]);
    expect(await seq(TENANT_SEQ)).toEqual(tenantBefore);
    expect(await seq(TOKEN_SEQ)).toEqual(tokenBefore);
  });

  it('已用编号越过序列（只导数据不带序列状态）：首次写入撞主键、事务回滚；执行脚本后接着已用的最大编号往后取', async () => {
    // 模拟恢复了另一份库的数据而序列停在原处：租户 177、178 与令牌 9、10 已被占用
    await owner.query(
      'INSERT INTO system_tenant (id, name, contact_name, status, websites, package_id, expire_time, account_count) ' +
        `VALUES (177, $1, 'restore', 0, '', 111, '2099-01-01 00:00:00', 5), (178, $2, 'restore', 0, '', 111, '2099-01-01 00:00:00', 5)`,
      [`deploy-restore-a-${tag}`, `deploy-restore-b-${tag}`],
    );
    await owner.query(
      'INSERT INTO system_oauth2_refresh_token (id, user_id, refresh_token, user_type, client_id, expires_time, tenant_id) ' +
        `VALUES (9, 1, $1, 2, 'default', '2099-01-01 00:00:00', 1)`,
      [randomBytes(16).toString('hex')],
    );
    await owner.query(
      'INSERT INTO system_oauth2_access_token (id, user_id, user_type, user_info, access_token, refresh_token, client_id, expires_time, tenant_id) ' +
        `VALUES (10, 1, 2, '{}', $1, $2, 'default', '2099-01-01 00:00:00', 1)`,
      [randomBytes(16).toString('hex'), randomBytes(16).toString('hex')],
    );
    const rolesBefore = await scalar("SELECT COUNT(*) AS v FROM system_role WHERE code = 'tenant_admin'");
    const name = `deploy-ahead-${tag}`;
    const username = `ahead${tag}`;
    expect(await failureOf(tenants.createTenant(op, tenantReq(name, username)))).toBe('sqlstate 23505 pk_system_tenant');
    await expectNothingLeft(name, username, rolesBefore);

    const tokenUser = await adminOf(175n);
    const tokenRows = await scalar('SELECT COUNT(*) AS v FROM system_oauth2_refresh_token');
    expect(await failureOf(tokens.createAccessToken(TenantScope.of(175n), tokenUser, 2, 'default', null))).toBe(
      'sqlstate 23505 pk_system_oauth2_refresh_token',
    );
    expect(await scalar('SELECT COUNT(*) AS v FROM system_oauth2_refresh_token')).toBe(tokenRows);

    expect(await runDeploy(deployRole, deployPassword)).toEqual([
      'system_tenant_seq next=179 used=178',
      'system_oauth2_access_token_seq next=11 used=10',
    ]);
    const tenantId = await tenants.createTenant(op, tenantReq(name, username));
    expect(tenantId).toBe(179n);
    const created = await tokens.createAccessToken(TenantScope.of(tenantId), await adminOf(tenantId), 2, 'default', null);
    expect([await refreshIdOf(created.refreshToken), created.id]).toEqual([11n, 12n]);
  });

  it('部署账号受行级安全限制、看不到高位编号：报错退出，两条序列都不改，也不改表的 RLS', async () => {
    // 自定义业务表（所有者为导入用的账号）启用 RLS：部署账号只看得到租户 101，所有者看得到 9001
    const table = `it_rls_orders_${tag}`;
    await owner.query(`CREATE TABLE ${ident(table)} (id int8 NOT NULL PRIMARY KEY, tenant_id int8 NOT NULL)`);
    await owner.query(`INSERT INTO ${ident(table)} VALUES (1, 101), (2, 9001)`);
    await owner.query(`GRANT SELECT ON ${ident(table)} TO ${ident(deployRole)}`);
    await owner.query(`ALTER TABLE ${ident(table)} ENABLE ROW LEVEL SECURITY`);
    await owner.query(`CREATE POLICY only_101 ON ${ident(table)} FOR SELECT TO ${ident(deployRole)} USING (tenant_id = 101)`);
    const deploy = clientOf(databaseName, deployRole, deployPassword);
    await deploy.connect();
    try {
      expect((await deploy.query<{ v: string }>(`SELECT MAX(tenant_id) AS v FROM ${ident(table)}`)).rows[0].v).toBe('101');
    } finally {
      await deploy.end();
    }
    expect(await scalar(`SELECT MAX(tenant_id) AS v FROM ${ident(table)}`)).toBe(9001n);
    const tenantBefore = await seq(TENANT_SEQ);
    const tokenBefore = await seq(TOKEN_SEQ);
    await expect(runDeploy(deployRole, deployPassword)).rejects.toThrow(
      `当前账号读取 ${table} 时受行级安全策略限制，看不到全部行，已用的最大编号可能被隐藏，没有改任何序列`,
    );
    expect(await seq(TENANT_SEQ)).toEqual(tenantBefore);
    expect(await seq(TOKEN_SEQ)).toEqual(tokenBefore);
    expect(await scalar(`SELECT CAST(relrowsecurity AS int) AS v FROM pg_class WHERE relname = '${table}'`)).toBe(1n);

    // DBA 解除这张表的 RLS 之后，另有令牌越过序列（63001），且部署账号的令牌序列 UPDATE 被撤回：先检查后推进，租户序列也不动
    await owner.query(`ALTER TABLE ${ident(table)} DISABLE ROW LEVEL SECURITY`);
    await owner.query(
      'INSERT INTO system_oauth2_access_token (id, user_id, user_type, user_info, access_token, refresh_token, client_id, expires_time, tenant_id) ' +
        `VALUES (63001, 1, 2, '{}', $1, $2, 'default', '2099-01-01 00:00:00', 1)`,
      [randomBytes(16).toString('hex'), randomBytes(16).toString('hex')],
    );
    await owner.query(`REVOKE UPDATE ON SEQUENCE ${TOKEN_SEQ} FROM ${ident(deployRole)}`);
    await expect(runDeploy(deployRole, deployPassword)).rejects.toThrow(
      `当前账号对序列 ${TOKEN_SEQ} 缺少 SELECT 或 UPDATE 权限（setval 要 UPDATE），没有改任何序列`,
    );
    expect(await seq(TENANT_SEQ)).toEqual(tenantBefore);
    expect(await seq(TOKEN_SEQ)).toEqual(tokenBefore);

    // 补回权限后执行两次：两条序列一起推到位，第二次不改
    await owner.query(`GRANT UPDATE ON SEQUENCE ${TOKEN_SEQ} TO ${ident(deployRole)}`);
    const expected = ['system_tenant_seq next=9002 used=9001', 'system_oauth2_access_token_seq next=63002 used=63001'];
    expect(await runDeploy(deployRole, deployPassword)).toEqual(expected);
    const tenantAfter = await seq(TENANT_SEQ);
    const tokenAfter = await seq(TOKEN_SEQ);
    expect([tenantAfter.next, tokenAfter.next]).toEqual([9002n, 63002n]);
    expect(await runDeploy(deployRole, deployPassword)).toEqual(expected);
    expect(await seq(TENANT_SEQ)).toEqual(tenantAfter);
    expect(await seq(TOKEN_SEQ)).toEqual(tokenAfter);
  });
});
