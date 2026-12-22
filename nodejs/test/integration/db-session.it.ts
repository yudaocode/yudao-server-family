/**
 * 独占会话在真实 mysql2 3.26.1 与 MySQL（--db postgresql 时为 pg 8.23.1 与 PostgreSQL）上的驱动行为。数据源经本机 TCP 转发连接数据库，转发可以按连接停住：两个方向的数据都丢弃、
 * 客户端的 FIN 也不转给上游、不应答（allowHalfOpen），等同数据库或网络无响应；恢复（thaw）时补发 FIN，等同网络恢复。核对：
 * - 只调用 mysql2 PoolConnection#destroy 时，已发出的语句不结束，对端不应答时 socket 也不关（只是 stream.end 半关闭）；
 * - DbSession#within 到期：抛出超时、本地 socket 立即关闭、连接移出连接池，之后的语句用新连接；服务端在读到断开后结束会话、
 *   收回命名锁（网络一直不通时要等服务端自己的超时，这里不覆盖）。
 * 时限用 300 毫秒（受控的停住，不依赖默认值）；短信签发的正常回归在 sms-code.it.ts，用默认时限。
 * PostgreSQL 的锁是会话级 advisory 锁，会话编号为 pg_backend_pid()。pg 8.23 的 Client#end 有进行中的语句时直接关闭 socket、
 * 语句以 Connection terminated 结束；空闲时只发 Terminate 后 stream.end 半关闭，对端不应答时 socket 不关（同 mysql2 destroy），
 * 所以 DbSession#discard 两种驱动都另外 stream.destroy()。
 */
import { randomBytes } from 'node:crypto';
import net from 'node:net';

import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { DataSource } from 'typeorm';

import { createDataSource } from '../../src/framework/db/database.js';
import { DbSession, DbSessionTimeoutError } from '../../src/framework/db/session.js';
import { advisoryLockHolder, connect, disconnect, isPostgres, isSqlServer } from './support.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';

/** 转发的一条连接：frozen 后丢弃两个方向的数据、不转发客户端的 FIN；thaw 恢复转发并补发 FIN。 */
interface RelayPair {
  frozen: boolean;
  /** 停住期间丢弃的客户端字节数（语句已经发出）。 */
  dropped: number;
  /** 收到客户端的 FIN。 */
  clientEnded: boolean;
  thaw(): void;
}

class Relay {
  readonly pairs: RelayPair[] = [];
  private readonly server: net.Server;

  constructor(
    private readonly upstreamHost: string,
    private readonly upstreamPort: number,
  ) {
    this.server = net.createServer({ allowHalfOpen: true }, (client) => {
      const upstream = net.connect({ host: this.upstreamHost, port: this.upstreamPort, allowHalfOpen: true });
      const pair: RelayPair = {
        frozen: false,
        dropped: 0,
        clientEnded: false,
        thaw: () => {
          pair.frozen = false;
          if (pair.clientEnded) {
            upstream.end();
          }
        },
      };
      this.pairs.push(pair);
      client.on('data', (chunk: Buffer) => {
        if (pair.frozen) {
          pair.dropped += chunk.length;
        } else {
          upstream.write(chunk);
        }
      });
      upstream.on('data', (chunk) => {
        if (!pair.frozen) {
          client.write(chunk);
        }
      });
      client.on('end', () => {
        pair.clientEnded = true;
        if (!pair.frozen) {
          upstream.end();
        }
      });
      upstream.on('end', () => {
        if (!pair.frozen) {
          client.end();
        }
      });
      client.on('close', () => {
        if (!pair.frozen) {
          upstream.destroy();
        }
      });
      upstream.on('close', () => {
        client.destroy();
      });
      client.on('error', () => undefined);
      upstream.on('error', () => undefined);
    });
  }

  async listen(): Promise<number> {
    await new Promise<void>((resolve) => this.server.listen(0, '127.0.0.1', resolve));
    return (this.server.address() as net.AddressInfo).port;
  }

  latest(): RelayPair {
    const pair = this.pairs.at(-1);
    if (pair === undefined) {
      throw new Error('转发还没有连接');
    }
    return pair;
  }

  close(): Promise<void> {
    return new Promise((resolve) => this.server.close(() => resolve()));
  }
}

let resources: { dataSource: DataSource; redis: RedisClient };
let relay: Relay;
let relayed: DataSource;

beforeAll(async () => {
  resources = await connect();
  const url = new URL(process.env.YUDAO_TEST_DATABASE_URL ?? '');
  relay = new Relay(url.hostname, Number(url.port));
  url.port = String(await relay.listen());
  // 连接池上限 1：之后的语句只能用新连接，能看出废弃的连接没有回到池里
  relayed = await createDataSource({ url: url.toString(), poolSize: 1 });
});

afterAll(async () => {
  await relayed.destroy();
  await relay.close();
  await disconnect(resources);
});

async function settled<T>(promise: Promise<T>, ms: number): Promise<boolean> {
  let timer: NodeJS.Timeout | undefined;
  const done = await Promise.race([
    promise.then(
      () => true,
      () => true,
    ),
    new Promise<boolean>((resolve) => {
      timer = setTimeout(() => resolve(false), ms);
    }),
  ]);
  clearTimeout(timer);
  return done;
}

/** 等到条件成立（最多 10 秒）。 */
async function eventually(check: () => Promise<boolean> | boolean): Promise<void> {
  const deadline = Date.now() + 10_000;
  while (!(await check())) {
    expect(Date.now()).toBeLessThan(deadline);
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
}

async function scalar(dataSource: DataSource, sql: string, parameters: unknown[] = []): Promise<string | null> {
  const [row] = (await dataSource.query(sql, parameters)) as { v: unknown }[];
  return row.v === null ? null : String(row.v);
}

/** pg Client 里用到的部分。 */
interface PgClientInternals {
  end(): Promise<void>;
  readonly connection: { readonly stream: net.Socket };
}

const lockName = (): string => `it:db-session:${randomBytes(6).toString('hex')}`;

const pg = isPostgres();
const PG_LOCK_KEY = 'hashtextextended($1, 0)';
/** 取命名锁（不等待），同时取会话编号。 */
const LOCK_SQL = pg ? `SELECT pg_try_advisory_lock(${PG_LOCK_KEY}) AS v, pg_backend_pid() AS id` : 'SELECT GET_LOCK(?, 0) AS v, CONNECTION_ID() AS id';
const LOCKED = pg ? 'true' : '1';
const RELEASE_ALL_SQL = pg ? 'SELECT pg_advisory_unlock_all() AS v' : 'SELECT RELEASE_ALL_LOCKS() AS v';
const SESSION_ID_SQL = pg ? 'SELECT pg_backend_pid() AS v' : 'SELECT CONNECTION_ID() AS v';

/** 命名锁的持有会话（null 为没有人持有）。 */
async function lockHolder(name: string): Promise<string | null> {
  if (pg) {
    return advisoryLockHolder(resources.dataSource, PG_LOCK_KEY, [name]);
  }
  return scalar(resources.dataSource, 'SELECT IS_USED_LOCK(?) AS v', [name]);
}

async function sessionCount(id: string): Promise<string | null> {
  return pg
    ? scalar(resources.dataSource, 'SELECT COUNT(*) AS v FROM pg_stat_activity WHERE pid = $1', [id])
    : scalar(resources.dataSource, 'SELECT COUNT(*) AS v FROM information_schema.PROCESSLIST WHERE ID = ?', [id]);
}

describe.skipIf(isSqlServer())(`独占会话的驱动行为（真 ${pg ? 'PostgreSQL' : 'MySQL'}，经可停住的本机转发）`, () => {
  it.skipIf(pg)('只调用 mysql2 destroy：已发出的语句不结束，对端不应答时 socket 不关；关闭 socket、网络恢复后服务端收回命名锁', { timeout: 60_000 }, async () => {
    const name = lockName();
    const runner = relayed.createQueryRunner();
    const connection = (await runner.connect()) as { destroy(): void; stream: net.Socket };
    try {
      const [locked] = (await runner.query('SELECT GET_LOCK(?, 0) AS v, CONNECTION_ID() AS id', [name])) as { v: unknown; id: unknown }[];
      expect(String(locked.v)).toBe('1');
      const serverId = String(locked.id);
      const pair = relay.latest();

      pair.frozen = true;
      const pending = runner.query('SELECT RELEASE_ALL_LOCKS() AS v');
      // TypeORM 隔几个微任务才把语句交给 mysql2：等到语句的字节到达转发端再关闭
      await eventually(() => pair.dropped > 0);
      connection.destroy();
      expect(await settled(pending, 1_000)).toBe(false);
      // stream.end 已发出 FIN，对端不应答，socket 仍开着
      await eventually(() => pair.clientEnded);
      expect(connection.stream.destroyed).toBe(false);
      // 锁仍在服务端（会话没结束）
      expect(await scalar(resources.dataSource, 'SELECT IS_USED_LOCK(?) AS v', [name])).toBe(serverId);

      connection.stream.destroy();
      expect(connection.stream.destroyed).toBe(true);
      expect(await settled(pending, 200)).toBe(false);
      pair.thaw();
      await eventually(async () => (await scalar(resources.dataSource, 'SELECT IS_FREE_LOCK(?) AS v', [name])) === '1');
    } finally {
      await runner.release();
    }
  });

  it.runIf(pg)('pg Client#end 有进行中的语句时直接关闭 socket，语句以 Connection terminated 结束；网络恢复后服务端收回 advisory 锁', { timeout: 60_000 }, async () => {
    const name = lockName();
    const runner = relayed.createQueryRunner();
    const client = (await runner.connect()) as PgClientInternals;
    const pair = relay.latest();
    try {
      const [locked] = (await runner.query(LOCK_SQL, [name])) as { v: unknown; id: unknown }[];
      expect(String(locked.v)).toBe(LOCKED);
      const serverId = String(locked.id);

      pair.frozen = true;
      const pending = runner.query(RELEASE_ALL_SQL);
      pending.catch(() => undefined);
      await eventually(() => pair.dropped > 0);
      const ending = client.end();
      // 与 mysql2 的 destroy 不同：pg 8.23 的 end 见到进行中的语句就 stream.destroy()
      await expect(pending).rejects.toThrow(/Connection terminated/);
      expect(client.connection.stream.destroyed).toBe(true);
      await ending;
      await eventually(() => pair.clientEnded);
      // 网络不通期间服务端看不到断开，锁还在
      expect(await lockHolder(name)).toBe(serverId);
      pair.thaw();
      await eventually(async () => (await lockHolder(name)) === null);
    } finally {
      pair.thaw();
      await runner.release();
    }
  });

  it.runIf(pg)('pg Client#end 空闲时只发 Terminate 后 stream.end 半关闭：对端不应答时 socket 不关、锁还在；关闭 socket、网络恢复后服务端收回 advisory 锁', { timeout: 60_000 }, async () => {
    const name = lockName();
    const runner = relayed.createQueryRunner();
    const client = (await runner.connect()) as PgClientInternals;
    const pair = relay.latest();
    try {
      const [locked] = (await runner.query(LOCK_SQL, [name])) as { v: unknown; id: unknown }[];
      expect(String(locked.v)).toBe(LOCKED);
      const serverId = String(locked.id);

      pair.frozen = true;
      const ending = client.end();
      await eventually(() => pair.clientEnded);
      expect(await settled(ending, 1_000)).toBe(false);
      expect(client.connection.stream.destroyed).toBe(false);
      expect(await lockHolder(name)).toBe(serverId);

      // DbSession#discard 因此在 end 之后另外 stream.destroy()
      client.connection.stream.destroy();
      await ending;
      expect(await lockHolder(name)).toBe(serverId);
      pair.thaw();
      await eventually(async () => (await lockHolder(name)) === null);
    } finally {
      pair.thaw();
      await runner.release();
    }
  });

  it('within 到期：抛出超时、本地 socket 立即关闭；网络恢复后服务端结束会话、收回命名锁；连接不回池，之后的语句用新连接', { timeout: 60_000 }, async () => {
    const name = lockName();
    const session = await DbSession.open(relayed);
    const [locked] = (await session.manager.query(LOCK_SQL, [name])) as { v: unknown; id: unknown }[];
    expect(String(locked.v)).toBe(LOCKED);
    const serverId = String(locked.id);
    const pair = relay.latest();
    // 会话独占的物理连接：MysqlQueryRunner#databaseConnection 是 mysql2 PoolConnection（stream 为 socket），
    // PostgresQueryRunner#databaseConnection 是 pg Client（connection.stream 为 socket）
    const connection = (session.manager.queryRunner as unknown as { databaseConnection: { stream?: net.Socket; connection?: { stream: net.Socket } } })
      .databaseConnection;
    const socket = (pg ? connection.connection?.stream : connection.stream) as net.Socket;

    pair.frozen = true;
    const started = Date.now();
    const error = await session.within(300, (manager) => manager.query(RELEASE_ALL_SQL)).catch((caught: unknown) => caught);
    const elapsed = Date.now() - started;
    expect(error).toBeInstanceOf(DbSessionTimeoutError);
    expect(elapsed).toBeGreaterThanOrEqual(290);
    expect(elapsed).toBeLessThan(2_000);
    expect(pair.dropped).toBeGreaterThan(0);
    expect(socket.destroyed).toBe(true);
    await eventually(() => pair.clientEnded);
    // 网络不通期间服务端看不到断开，锁还在
    expect(await lockHolder(name)).toBe(serverId);

    pair.thaw();
    await eventually(async () => (await sessionCount(serverId)) === '0');
    expect(await lockHolder(name)).toBeNull();

    // 连接池上限 1：废弃的连接已移出，新语句经新的转发连接
    const before = relay.pairs.length;
    const nextId = await scalar(relayed, SESSION_ID_SQL);
    expect(nextId).not.toBe(serverId);
    expect(relay.pairs.length).toBe(before + 1);
  });
});
