/**
 * 故障路径：真实数据库（MySQL 或 PostgreSQL）错误写日志时不带 SQL 与绑定值；Redis 暂停应答或断线时，访问令牌缓存尽力写入与删除，
 * 已提交数据库事务的签发、刷新、登出在有限时间内完成，结果以数据库为准。
 */
import { createConnection, createServer, type Server, type Socket } from 'node:net';

import { QueryFailedError, type DataSource } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { createRootLogger } from '../../src/framework/config/logger.js';
import { connectRedis, REDIS_COMMAND_TIMEOUT_MS, type RedisClient } from '../../src/framework/redis/redis.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { OAuth2ClientRepository } from '../../src/system/oauth2/oauth2-client.repository.js';
import { OAuth2ClientService } from '../../src/system/oauth2/oauth2-client.service.js';
import { OAuth2TokenRepository } from '../../src/system/oauth2/oauth2-token.repository.js';
import { OAuth2TokenService } from '../../src/system/oauth2/oauth2-token.service.js';
import { UserRepository } from '../../src/system/user/user.repository.js';
import { UserService } from '../../src/system/user/user.service.js';
import { clock, connect, createTenant, createUser, disconnect, exec, isPostgres, isSqlServer, suffix } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };

beforeAll(async () => {
  resources = await connect();
});

afterAll(async () => {
  await disconnect(resources);
});

function tokenService(redis: RedisClient): OAuth2TokenService {
  const { dataSource } = resources;
  return new OAuth2TokenService(
    dataSource,
    redis,
    new UserService(dataSource, clock, new UserRepository()),
    new OAuth2ClientService(dataSource, new OAuth2ClientRepository(), clock),
    new OAuth2TokenRepository(clock),
  );
}

async function fixture() {
  const tag = suffix();
  const tenantId = await createTenant(resources.dataSource, `it-fail-${tag}`);
  const userId = await createUser(resources.dataSource, tenantId, `fail${tag}`, 'pass1234');
  return { userId, scope: TenantScope.of(tenantId) };
}

async function timed<T>(promise: Promise<T>): Promise<{ value: T; ms: number }> {
  const start = performance.now();
  const value = await promise;
  return { value, ms: performance.now() - start };
}

/** 把令牌服务的 Redis 连接经本地 TCP 转发接到测试 Redis，可以随时切断，模拟 Redis 不可达。 */
async function startProxy(redisUrl: string): Promise<{ url: string; cut: () => Promise<void> }> {
  const target = new URL(redisUrl);
  const sockets = new Set<Socket>();
  const server: Server = createServer((client) => {
    const upstream = createConnectionTo(target);
    for (const socket of [client, upstream]) {
      sockets.add(socket);
      socket.on('error', () => undefined);
      socket.on('close', () => {
        client.destroy();
        upstream.destroy();
      });
    }
    client.pipe(upstream);
    upstream.pipe(client);
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  if (address === null || typeof address === 'string') {
    throw new Error('取不到转发端口');
  }
  const url = new URL(redisUrl);
  url.hostname = '127.0.0.1';
  url.port = String(address.port);
  return {
    url: url.toString(),
    cut: async () => {
      const closed = new Promise<void>((resolve) => server.close(() => resolve()));
      for (const socket of sockets) {
        socket.destroy();
      }
      await closed;
    },
  };
}

function createConnectionTo(target: URL): Socket {
  return createConnection(Number(target.port), target.hostname);
}

describe('数据库错误日志', () => {
  it('真实数据库错误经日志输出时不带 SQL、绑定值与驱动错误原文', async () => {
    const secret = `secret-${suffix()}`;
    let caught: unknown;
    try {
      await exec(
        resources.dataSource,
        'INSERT INTO system_tenant (name, contact_name, status, websites, package_id, expire_time, account_count) ' +
          "VALUES (?, 'it', ?, '', 0, '2099-01-01 00:00:00', 100)",
        [`${secret}-name`, `${secret}-status`],
      );
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(QueryFailedError);
    // 原始错误确实带着数据：消息里有绑定值，parameters、driverError.sql 里有全部参数
    expect(JSON.stringify({ ...(caught as object), message: (caught as Error).message })).toContain(`${secret}-status`);
    expect((caught as QueryFailedError).parameters).toContain(`${secret}-name`);

    const lines: string[] = [];
    createRootLogger('debug', { write: (line: string) => lines.push(line) })
      .child({ module: 'web' })
      .error({ path: '/admin-api/x', err: caught }, '系统异常');
    const output = lines.join('');
    expect(output).not.toContain(secret);
    expect(output).not.toContain('INSERT');
    const err = (JSON.parse(output) as { err: Record<string, unknown> }).err;
    if (isPostgres()) {
      // invalid_text_representation；pg 的错误没有 errno
      expect(err).toMatchObject({ type: 'QueryFailedError', code: '22P02' });
      expect(err).not.toHaveProperty('errno');
    } else if (isSqlServer()) {
      expect(err).toMatchObject({ type: 'QueryFailedError', code: 'EREQUEST' });
    } else {
      expect(err).toMatchObject({ type: 'QueryFailedError', code: 'ER_TRUNCATED_WRONG_VALUE_FOR_FIELD', errno: 1366 });
    }
  });
});

describe('Redis 故障时访问令牌缓存尽力而为', () => {
  // 一条缓存命令最多等一个命令超时；签发先写缓存，刷新删旧缓存再写新缓存，登出删缓存
  const bound = REDIS_COMMAND_TIMEOUT_MS * 2 + 1500;

  it('Redis 暂停应答（已发出的命令收不到回复）时签发、刷新、登出按时完成', async () => {
    const redis = await connectRedis(process.env.YUDAO_TEST_REDIS_URL ?? '', () => undefined);
    const tokens = tokenService(redis);
    const { userId, scope } = await fixture();
    // 暂停全部客户端的写命令（SET、DEL），读命令与 UNPAUSE 照常；finally 里恢复
    await resources.redis.sendCommand(['CLIENT', 'PAUSE', '20000', 'WRITE']);
    try {
      const created = await timed(tokens.createAccessToken(scope, userId, 2, 'default', null));
      expect(created.ms).toBeLessThan(bound);
      expect((await tokens.checkAccessToken(created.value.accessToken)).id).toBe(userId);

      const refreshed = await timed(tokens.refreshAccessToken(scope, created.value.refreshToken, 'default', null));
      expect(refreshed.ms).toBeLessThan(bound);
      expect((await tokens.checkAccessToken(refreshed.value.accessToken)).id).toBe(userId);

      const removed = await timed(tokens.removeAccessToken(scope, created.value.accessToken, null));
      expect(removed.ms).toBeLessThan(bound);
      expect(removed.value?.id).toBe(created.value.id);
      await expect(tokens.checkAccessToken(refreshed.value.accessToken)).rejects.toMatchObject({ code: 401 });
    } finally {
      await resources.redis.sendCommand(['CLIENT', 'UNPAUSE']);
      await redis.close();
    }
  });

  it('Redis 断线（重连被拒）时命令立即失败，签发、刷新、登出不排队等待', async () => {
    const proxy = await startProxy(process.env.YUDAO_TEST_REDIS_URL ?? '');
    const redis = await connectRedis(proxy.url, () => undefined);
    const tokens = tokenService(redis);
    const { userId, scope } = await fixture();
    try {
      await proxy.cut();
      const deadline = Date.now() + 5000;
      while (redis.isReady && Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 20));
      }
      expect(redis.isReady).toBe(false);

      const offlineBound = 500;
      const created = await timed(tokens.createAccessToken(scope, userId, 2, 'default', null));
      expect(created.ms).toBeLessThan(offlineBound);
      expect((await tokens.checkAccessToken(created.value.accessToken)).id).toBe(userId);
      expect(await resources.redis.exists(`oauth2_access_token:${created.value.accessToken}`)).toBe(0);

      const refreshed = await timed(tokens.refreshAccessToken(scope, created.value.refreshToken, 'default', null));
      expect(refreshed.ms).toBeLessThan(offlineBound);

      const removed = await timed(tokens.removeAccessToken(scope, created.value.accessToken, null));
      expect(removed.ms).toBeLessThan(offlineBound);
      expect(removed.value?.id).toBe(created.value.id);
      await expect(tokens.checkAccessToken(refreshed.value.accessToken)).rejects.toMatchObject({ code: 401 });
    } finally {
      redis.destroy();
    }
  });
});
