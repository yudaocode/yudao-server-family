/**
 * 真库集成测试的公共部分：连接 scripts/integration.sh 本轮新建的 MySQL 与 Redis，现场写入测试数据。
 */
import 'reflect-metadata';

import { randomBytes } from 'node:crypto';

import { hash } from '@node-rs/bcrypt';
import type { DataSource } from 'typeorm';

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

/** 同一 MySQL 服务器上的另一个空库（scripts/integration.sh 建的 `<库名>_peer`）。 */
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

async function insertId(dataSource: DataSource, sql: string, parameters: unknown[]): Promise<bigint> {
  const result = (await dataSource.query(sql, parameters)) as { insertId: number | string };
  return BigInt(result.insertId);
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
