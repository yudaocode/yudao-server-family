/**
 * 短信验证码签发锁（真 MySQL 或 PostgreSQL、真 Redis）：
 * MySQL 为独占连接上的 GET_LOCK 命名锁，PostgreSQL 为会话级 advisory 锁（pg_try_advisory_lock，挡表用 LOCK TABLE … ACCESS
 * EXCLUSIVE，会话编号为 pg_backend_pid()，advisory 锁本来按库隔离）。
 * - Redis 租期之外的互斥：另一个会话 LOCK TABLES 挡住验证码表，使第一次签发停在读库，期间删掉 Redis 签发锁（等同 10 秒租期到期），
 *   第二次签发拿到 Redis 锁后取不到 MySQL 命名锁、报发送过快；放开后只写入、只发送一条。
 * - 锁名带库名：同一服务器上另一个库的同一手机号不受影响，本库仍互斥；持锁连接被废弃后服务端收回锁。
 * - 受控的依赖错误（仓储在真实语句前后抛出 QueryFailedError）：释放语句报错、GET_LOCK 响应丢失时，持锁的物理连接被关闭、
 *   锁随会话收回，不回到连接池；已写入的验证码照常发送，之后的正常重试照常签发。
 * 只写、删本轮随机手机号的验证码行，短信发送用记录调用的替身。
 */
import { randomInt } from 'node:crypto';

import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { type DataSource, type EntityManager, QueryFailedError, type QueryRunner } from 'typeorm';

import { DbSession } from '../../src/framework/db/session.js';
import { ServiceException } from '../../src/framework/common/exception/service-exception.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { ErrorCodes } from '../../src/system/enums/error-code.js';
import { defaultSmsCodeConfig } from '../../src/system/sms/code/sms-code.config.js';
import { SmsCodeService } from '../../src/system/sms/code/sms-code.service.js';
import { SMS_SEND_LOCK_NAME_SQL, SmsRepository, smsSendLockKeyPg } from '../../src/system/sms/sms.repository.js';
import type { SmsService } from '../../src/system/sms/sms.service.js';
import { advisoryLockHolder, clock, connect, connectPeerDatabase, disconnect, exec, isPostgres, isSqlServer } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };
let peer: DataSource;
const pg = isPostgres();

beforeAll(async () => {
  resources = await connect();
  peer = await connectPeerDatabase();
});

afterAll(async () => {
  await peer.destroy();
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

async function errorCode(promise: Promise<unknown>): Promise<number | null> {
  try {
    await promise;
    return null;
  } catch (error) {
    if (error instanceof ServiceException) {
      return error.code;
    }
    throw error;
  }
}

function randomMobile(): string {
  return `139${String(randomInt(0, 100_000_000)).padStart(8, '0')}`;
}

function randomIp(): string {
  return `10.${randomInt(0, 256)}.${randomInt(0, 256)}.${randomInt(1, 255)}`;
}

/** 本库里这个手机号的签发锁由哪个连接持有（null 为没有）。 */
async function lockOwner(dataSource: DataSource, mobile: string): Promise<string | null> {
  if (pg) {
    return advisoryLockHolder(dataSource, smsSendLockKeyPg(dataSource), [mobile]);
  }
  const [row] = (await dataSource.query(`SELECT IS_USED_LOCK(${SMS_SEND_LOCK_NAME_SQL}) AS owner`, [mobile])) as { owner: unknown }[];
  return row.owner === null ? null : String(row.owner);
}

async function connectionAlive(dataSource: DataSource, id: string): Promise<boolean> {
  const sql = pg ? 'SELECT COUNT(*) AS n FROM pg_stat_activity WHERE pid = $1' : 'SELECT COUNT(*) AS n FROM information_schema.PROCESSLIST WHERE ID = ?';
  const [row] = (await dataSource.query(sql, [id])) as { n: unknown }[];
  return Number(row.n) > 0;
}

async function connectionId(manager: EntityManager): Promise<string> {
  const [row] = (await manager.query(pg ? 'SELECT pg_backend_pid() AS id' : 'SELECT CONNECTION_ID() AS id')) as { id: unknown }[];
  return String(row.id);
}

/** 服务端处理断开是异步的：等到条件成立（最多 10 秒）。 */
async function eventually(check: () => Promise<boolean>): Promise<void> {
  const deadline = Date.now() + 10_000;
  while (!(await check())) {
    expect(Date.now()).toBeLessThan(deadline);
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

function interrupted(sql: string): QueryFailedError {
  return new QueryFailedError(sql, [], Object.assign(new Error('Query execution was interrupted'), { code: 'ER_QUERY_INTERRUPTED', errno: 1317 }));
}

function service(repository: SmsRepository, sent: string[], sendFrequencyMs?: number): SmsCodeService {
  const sms = {
    sendSingleSms: async (_operator: unknown, target: string) => {
      sent.push(target);
      return 1n;
    },
  };
  const config = { ...defaultSmsCodeConfig(), ...(sendFrequencyMs === undefined ? {} : { sendFrequencyMs }) };
  return new SmsCodeService(resources.dataSource, repository, sms as unknown as SmsService, resources.redis, clock, config);
}

async function todayIndexes(mobile: string): Promise<number[]> {
  const rows = await exec<{ today_index: unknown }[]>(resources.dataSource, 'SELECT today_index FROM system_sms_code WHERE mobile = ? ORDER BY id', [mobile]);
  return rows.map((row) => Number(row.today_index));
}

/** 另一个会话挡住验证码表的读写：MySQL LOCK TABLES … WRITE；PostgreSQL 在事务里 LOCK TABLE … ACCESS EXCLUSIVE。 */
async function lockSmsCodeTable(blocker: QueryRunner): Promise<void> {
  if (pg) {
    await blocker.startTransaction();
    await blocker.query('LOCK TABLE system_sms_code IN ACCESS EXCLUSIVE MODE');
  } else {
    await blocker.query('LOCK TABLES system_sms_code WRITE');
  }
}

async function unlockSmsCodeTable(blocker: QueryRunner): Promise<void> {
  if (pg) {
    if (blocker.isTransactionActive) {
      await blocker.rollbackTransaction();
    }
  } else {
    await blocker.query('UNLOCK TABLES');
  }
}

describe.skipIf(isSqlServer())(`短信验证码签发（真 ${pg ? 'PostgreSQL' : 'MySQL'}、真 Redis）`, () => {
  it('Redis 租期在读库期间失效：后来者报发送过快，只签发一条', { timeout: 60_000 }, async () => {
    const { dataSource, redis } = resources;
    const mobile = randomMobile();
    const sent: string[] = [];
    const codes = service(new SmsRepository(), sent);
    const send = (): Promise<void> => codes.sendSmsCode(TenantScope.of(1n), null, mobile, 1, randomIp());
    const blocker = dataSource.createQueryRunner();
    try {
      await lockSmsCodeTable(blocker);
      const first = send();
      first.catch(() => undefined);
      // 第一次签发取到数据库签发锁后停在读验证码表
      await eventually(async () => (await lockOwner(dataSource, mobile)) !== null);
      expect(await settled(first, 300)).toBe(false);
      await redis.del(`sms_code_send_lock:${mobile}`);

      const second = errorCode(send());
      // 修订前后来者会同样停在读库，表锁放开后再写入第二条
      const secondDone = await settled(second, 10_000);
      await unlockSmsCodeTable(blocker);
      expect(secondDone).toBe(true);
      expect(await second).toBe(ErrorCodes.SMS_CODE_SEND_TOO_FAST.code);

      await first;
      expect(await todayIndexes(mobile)).toEqual([1]);
      expect(sent).toEqual([mobile]);
      expect(await lockOwner(dataSource, mobile)).toBeNull();
      expect(await redis.get(`sms_code_send_lock:${mobile}`)).toBeNull();
    } finally {
      await unlockSmsCodeTable(blocker).catch(() => undefined);
      await blocker.release();
      await exec(dataSource, 'DELETE FROM system_sms_code WHERE mobile = ?', [mobile]);
    }
  });

  it('Redis 租期在等连接时失效：两次签发同时首次取数据库锁，最多签发一条', { timeout: 180_000 }, async () => {
    const { dataSource, redis } = resources;
    // OceanBase 首次并发 GET_LOCK 同一名字时可能都返回 1，是否重叠看时机，每轮换新手机号
    for (let round = 0; round < 20; round++) {
      const mobile = randomMobile();
      const key = `sms_code_send_lock:${mobile}`;
      const sent: string[] = [];
      const codes = service(new SmsRepository(), sent);
      const send = (): Promise<number | null> => errorCode(codes.sendSmsCode(TenantScope.of(1n), null, mobile, 1, randomIp()));
      // 占满连接池（connect 的 poolSize），两次签发拿到 Redis 锁后都排队等连接
      const blockers = Array.from({ length: 10 }, () => dataSource.createQueryRunner());
      try {
        await Promise.all(blockers.map((blocker) => blocker.connect()));
        const first = send();
        await eventually(async () => (await redis.get(key)) !== null);
        await redis.del(key);
        const second = send();
        await eventually(async () => (await redis.get(key)) !== null);
        expect(await settled(Promise.race([first, second]), 50)).toBe(false);
        await Promise.all(blockers.map((blocker) => blocker.release()));

        for (const code of await Promise.all([first, second])) {
          expect([null, ErrorCodes.SMS_CODE_SEND_TOO_FAST.code]).toContain(code);
        }
        const indexes = await todayIndexes(mobile);
        expect(indexes.length).toBeLessThanOrEqual(1);
        expect(sent).toHaveLength(indexes.length);
        expect(await redis.get(key)).toBeNull();
      } finally {
        await Promise.all(blockers.filter((blocker) => !blocker.isReleased).map((blocker) => blocker.release()));
        await exec(dataSource, 'DELETE FROM system_sms_code WHERE mobile = ?', [mobile]);
      }
    }
  });

  it('锁名带库名：另一个库的同一手机号取得到，本库互斥；持锁连接废弃后本库取得到', { timeout: 60_000 }, async () => {
    const { dataSource } = resources;
    const repository = new SmsRepository();
    const mobile = randomMobile();
    const holder = await DbSession.open(dataSource);
    const local = await DbSession.open(dataSource);
    const other = await DbSession.open(peer);
    try {
      const currentDb = pg ? 'SELECT current_database() AS db' : 'SELECT DATABASE() AS db';
      const [mine] = (await holder.manager.query(currentDb)) as { db: string }[];
      const [theirs] = (await other.manager.query(currentDb)) as { db: string }[];
      expect(theirs.db).not.toBe(mine.db);

      expect(await repository.tryLockMobile(holder.manager, mobile)).toBe(true);
      expect(await repository.tryLockMobile(local.manager, mobile)).toBe(false);
      expect(await repository.tryLockMobile(other.manager, mobile)).toBe(true);

      const holderId = await connectionId(holder.manager);
      await holder.discard();
      await eventually(async () => !(await connectionAlive(dataSource, holderId)));
      expect(await repository.tryLockMobile(local.manager, mobile)).toBe(true);
      expect(await repository.releaseSessionLocks(local.manager)).toBe(1);
      expect(await repository.releaseSessionLocks(other.manager)).toBe(1);
    } finally {
      await holder.discard();
      await local.discard();
      await other.discard();
    }
  });

  it('同一会话重复取锁会累加：MySQL RELEASE_ALL_LOCKS 返回 2（只有 1 才说明恰好放开签发锁）；PostgreSQL 在 pg_locks 里仍是一行、按 1 计，unlock_all 全部放开', async () => {
    const repository = new SmsRepository();
    const mobile = randomMobile();
    const session = await DbSession.open(resources.dataSource);
    try {
      expect(await repository.tryLockMobile(session.manager, mobile)).toBe(true);
      expect(await repository.tryLockMobile(session.manager, mobile)).toBe(true);
      const releaseOne = pg
        ? `SELECT pg_advisory_unlock(${smsSendLockKeyPg(resources.dataSource)}) AS released`
        : `SELECT RELEASE_LOCK(${SMS_SEND_LOCK_NAME_SQL}) AS released`;
      const [row] = (await session.manager.query(releaseOne, [mobile])) as { released: unknown }[];
      expect(String(row.released)).toBe(pg ? 'true' : '1');
      // 放开一次之后仍持有
      expect(await lockOwner(resources.dataSource, mobile)).not.toBeNull();
      expect(await repository.tryLockMobile(session.manager, mobile)).toBe(true);
      expect(await repository.releaseSessionLocks(session.manager)).toBe(pg ? 1 : 2);
      expect(await lockOwner(resources.dataSource, mobile)).toBeNull();
    } finally {
      await session.discard();
    }
  });

  it('释放语句报错（会话与锁都还在）：持锁连接被关闭、锁收回，验证码照常发送；之后正常重试照常签发', { timeout: 60_000 }, async () => {
    const { dataSource, redis } = resources;
    const mobile = randomMobile();
    const holders: string[] = [];
    let failures = 1;
    class FailingRelease extends SmsRepository {
      override async releaseSessionLocks(manager: EntityManager): Promise<number | null> {
        holders.push(await connectionId(manager));
        if (failures > 0) {
          failures--;
          throw interrupted('SELECT RELEASE_ALL_LOCKS() AS released');
        }
        return super.releaseSessionLocks(manager);
      }
    }
    const sent: string[] = [];
    // 紧接着重试不受发送间隔限制：MySQL DATETIME 把刚写入的 create_time 四舍五入到秒，可能比此刻晚不到 1 秒，间隔取 0 时
    // 「此刻 − create_time < 0」偶尔成立而报发送过快，这里取 −1 秒
    const codes = service(new FailingRelease(), sent, -1_000);
    try {
      await codes.sendSmsCode(TenantScope.of(1n), null, mobile, 1, randomIp());
      expect(sent).toEqual([mobile]);
      expect(await todayIndexes(mobile)).toEqual([1]);
      await eventually(async () => !(await connectionAlive(dataSource, holders[0])));
      expect(await lockOwner(dataSource, mobile)).toBeNull();
      expect(await redis.get(`sms_code_send_lock:${mobile}`)).toBeNull();

      await codes.sendSmsCode(TenantScope.of(1n), null, mobile, 1, randomIp());
      expect(sent).toEqual([mobile, mobile]);
      expect(await todayIndexes(mobile)).toEqual([1, 2]);
      expect(holders[1]).not.toBe(holders[0]);
      // 确认释放的连接回到连接池
      expect(await connectionAlive(dataSource, holders[1])).toBe(true);
      expect(await lockOwner(dataSource, mobile)).toBeNull();
    } finally {
      await exec(dataSource, 'DELETE FROM system_sms_code WHERE mobile = ?', [mobile]);
    }
  });

  it('签发锁已在服务端取到而响应丢失（MySQL GET_LOCK、PostgreSQL pg_try_advisory_lock）：原错误抛出（不是发送过快）、持锁连接被关闭；之后正常重试照常签发', { timeout: 60_000 }, async () => {
    const { dataSource, redis } = resources;
    const mobile = randomMobile();
    const holders: string[] = [];
    let failures = 1;
    const lost = interrupted('SELECT GET_LOCK(?, 0) AS locked');
    class LostResponse extends SmsRepository {
      override async tryLockMobile(manager: EntityManager, target: string): Promise<boolean> {
        const locked = await super.tryLockMobile(manager, target);
        if (failures > 0) {
          failures--;
          holders.push(await connectionId(manager));
          throw lost;
        }
        return locked;
      }
    }
    const sent: string[] = [];
    const codes = service(new LostResponse(), sent);
    try {
      await expect(codes.sendSmsCode(TenantScope.of(1n), null, mobile, 1, randomIp())).rejects.toBe(lost);
      await eventually(async () => !(await connectionAlive(dataSource, holders[0])));
      expect(await lockOwner(dataSource, mobile)).toBeNull();
      expect(await redis.get(`sms_code_send_lock:${mobile}`)).toBeNull();
      expect(await todayIndexes(mobile)).toEqual([]);
      expect(sent).toEqual([]);

      await codes.sendSmsCode(TenantScope.of(1n), null, mobile, 1, randomIp());
      expect(sent).toEqual([mobile]);
      expect(await todayIndexes(mobile)).toEqual([1]);
      expect(await lockOwner(dataSource, mobile)).toBeNull();
    } finally {
      await exec(dataSource, 'DELETE FROM system_sms_code WHERE mobile = ?', [mobile]);
    }
  });
});
