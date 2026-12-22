/**
 * 真库集成测试的公共部分：连接 scripts/integration.sh 本轮新建的 数据库（MySQL，或 --db 指定的 PostgreSQL、SQL Server）与 Redis，
 * 现场写入测试数据。
 */
import 'reflect-metadata';

import { randomBytes } from 'node:crypto';

import { hash } from '@node-rs/bcrypt';
import type { DataSource } from 'typeorm';

import { sequenceOf } from '../../src/framework/db/columns.js';
import { createDataSource } from '../../src/framework/db/database.js';
import { ZoneClock } from '../../src/framework/db/zone-clock.js';
import { connectRedis, type RedisClient } from '../../src/framework/redis/redis.js';

function required(name: string): string {
  const value = process.env[name];
  if (!value) {
    throw new Error(`缺少环境变量 ${name}，请通过 pnpm test:integration（scripts/integration.sh）运行`);
  }
  return value;
}

export const clock = new ZoneClock('Asia/Shanghai');

export async function connect(): Promise<{ dataSource: DataSource; redis: RedisClient }> {
  const dataSource = await createDataSource({ url: required('YUDAO_TEST_DATABASE_URL'), poolSize: 10 });
  const redis = await connectRedis(required('YUDAO_TEST_REDIS_URL'), () => undefined);
  return { dataSource, redis };
}

/** 同一数据库服务器上的另一个空库（scripts/integration.sh 建的 `<库名>_peer`）。 */
export function connectPeerDatabase(): Promise<DataSource> {
  return createDataSource({ url: required('YUDAO_TEST_PEER_DATABASE_URL'), poolSize: 2 });
}

export async function disconnect(resources: { dataSource: DataSource; redis: RedisClient }): Promise<void> {
  await resources.redis.close();
  await resources.dataSource.destroy();
}

export function suffix(): string {
  return randomBytes(4).toString('hex');
}

/** 本轮库是 PostgreSQL（scripts/integration.sh --db postgresql）。 */
export function isPostgres(): boolean {
  return /^postgres(ql)?:/.test(required('YUDAO_TEST_DATABASE_URL'));
}

/** 本轮库是 SQL Server（scripts/integration.sh --db sqlserver）。 */
export function isSqlServer(): boolean {
  return required('YUDAO_TEST_DATABASE_URL').startsWith('sqlserver:');
}

/** 用例名里的数据库。 */
export function dbName(): string {
  return isPostgres() ? 'PostgreSQL' : isSqlServer() ? 'SQL Server' : 'MySQL';
}

/**
 * 用例里的 SQL 按 MySQL 写，SQL Server 上占位符换成 `@n`（从 0 起）、bit 字面量换成 0/1；PostgreSQL 上改写：占位符 `?` 换成 `$n`，`b'0'`/`b'1'` 换成不定类型的 `'0'`/`'1'`（`int2` 的
 * `deleted` 与 `bool` 列都接受），反引号换成双引号。用例的 SQL 字面量里不含 `?`。
 */
export function dialectSql(sql: string): string {
  let index = 0;
  if (isSqlServer()) {
    return sql
      .replace(/\?/g, () => `@${index++}`)
      .replace(/b'([01])'/g, '$1')
      .replace(/`/g, '"');
  }
  if (!isPostgres()) {
    return sql;
  }
  return sql
    .replace(/\?/g, () => `$${++index}`)
    .replace(/b'([01])'/g, "'$1'")
    .replace(/`/g, '"');
}

/** bit(1) 列取成整数：MySQL `列 + 0`；PostgreSQL 的 `deleted` 是 int2、其余是 bool，SQL Server 是 bit，统一 CAST 成整数。结果按 String 比较。 */
export function bitSql(column: string): string {
  return isPostgres() || isSqlServer() ? `CAST(${column} AS INTEGER)` : `${column} + 0`;
}

/**
 * PostgreSQL：本库里 bigint 键 keySql 的 advisory 锁由哪个后端进程持有（null 为没有）。bigint 键在 pg_locks 里拆成
 * classid（高 32 位）、objid（低 32 位），objsubid 为 1；advisory 锁按库隔离，只看当前库。
 */
export async function advisoryLockHolder(dataSource: DataSource, keySql: string, parameters: unknown[]): Promise<string | null> {
  const rows = (await dataSource.query(
    `SELECT l.pid AS pid FROM pg_locks l CROSS JOIN (SELECT ${keySql} AS k) AS lock_key ` +
      "WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1 " +
      'AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database()) ' +
      'AND CAST(l.classid AS BIGINT) = ((lock_key.k >> 32) & 4294967295) AND CAST(l.objid AS BIGINT) = (lock_key.k & 4294967295)',
    parameters,
  )) as Array<{ pid: unknown }>;
  return rows.length === 0 ? null : String(rows[0].pid);
}

/**
 * 执行一条按 MySQL 写的语句（见 dialectSql）。SQL Server 上写自增主键的语句临时打开 IDENTITY_INSERT；datetime2 读出来整秒也带
 * `.000`，去掉全为 0 的小数，与 MySQL 的 datetime 文本一致。
 */
export async function exec<T = unknown>(dataSource: DataSource, sql: string, parameters: unknown[] = []): Promise<T> {
  if (!isSqlServer()) {
    return (await dataSource.query(dialectSql(sql), parameters)) as T;
  }
  const table = /^INSERT INTO (\w+) \(id,/.exec(sql)?.[1];
  const statement = table === undefined ? dialectSql(sql) : `SET IDENTITY_INSERT ${table} ON; ${dialectSql(sql)}; SET IDENTITY_INSERT ${table} OFF`;
  const result: unknown = await dataSource.query(statement, parameters);
  if (!Array.isArray(result)) {
    return result as T;
  }
  const text = (value: unknown) => (typeof value === 'string' ? value.replace(/^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\.0+$/, '$1') : value);
  return (result as Array<Record<string, unknown>>).map((line) => Object.fromEntries(Object.entries(line).map(([key, value]) => [key, text(value)]))) as T;
}

/**
 * 插入一行并返回主键：MySQL 取自增的 insertId；PostgreSQL 的表没有默认值，同应用（framework/db/columns.ts 的 sequenceOf）
 * 先取表的主键序列（`<表名>_seq`，刷新令牌取 system_oauth2_access_token_seq）的 nextval 写入 id，再 RETURNING。sql 形如
 * `INSERT INTO 表 (列…) VALUES (…)`，没有写 id 列。
 */
export async function insertId(dataSource: DataSource, sql: string, parameters: unknown[]): Promise<bigint> {
  if (isSqlServer()) {
    const [row] = (await dataSource.query(dialectSql(sql.replace(/\) VALUES \(/, ') OUTPUT INSERTED.id VALUES (')), parameters)) as Array<{ id: string }>;
    return BigInt(row!.id);
  }
  if (!isPostgres()) {
    const result = (await dataSource.query(sql, parameters)) as { insertId: number | string };
    return BigInt(result.insertId);
  }
  const match = /^INSERT INTO (\w+) \((.*?)\) VALUES \(/s.exec(sql);
  if (match === null) {
    throw new Error(`insertId 只接受 INSERT INTO 表 (列) VALUES (…)：${sql}`);
  }
  const [head, table] = match;
  const rewritten = `INSERT INTO ${table} (id, ${match[2]}) VALUES (nextval('${sequenceOf(table)}'), ${sql.slice(head.length)} RETURNING id`;
  const [row] = (await dataSource.query(dialectSql(rewritten), parameters)) as Array<{ id: number | string }>;
  return BigInt(row.id);
}

export function createTenant(dataSource: DataSource, name: string, status = 0): Promise<bigint> {
  return insertId(
    dataSource,
    'INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count) ' +
      "VALUES (?, 'it', ?, '', 0, '2099-01-01 00:00:00', 100)",
    [name, status],
  );
}

export async function createUser(
  dataSource: DataSource,
  tenantId: bigint,
  username: string,
  password: string,
  status = 0,
): Promise<bigint> {
  // 与 Spring BCryptPasswordEncoder 默认一致：$2a$、强度 10
  const encoded = await hash(password, { cost: 10, version: '2a' });
  return insertId(
    dataSource,
    'INSERT INTO system_users (username, password, nickname, dept_id, status, tenant_id) VALUES (?, ?, ?, 103, ?, ?)',
    [username, encoded, `昵称${username}`, status, tenantId.toString()],
  );
}
