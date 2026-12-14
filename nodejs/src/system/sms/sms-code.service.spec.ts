import 'reflect-metadata';

import { describe, expect, it } from 'vitest';
import type { DataSource, EntityManager } from 'typeorm';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import { ServiceException } from '../../framework/exception/service-exception.js';
import type { RedisClient } from '../../framework/redis/redis.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ErrorCodes } from '../error-code.js';
import { defaultSmsCodeConfig } from './sms-code.config.js';
import { RELEASE_SCRIPT, RESERVE_SCRIPT, sendLockDbName, SmsCodeService } from './sms-code.service.js';
import type { SmsCode, SmsRepository } from './sms.repository.js';
import type { SmsService } from './sms.service.js';

const MOBILE = '13800138000';
const LOCK_KEY = `sms_code_send_lock:${MOBILE}`;

/** 内存版 Redis：SET NX PX、三段签发用的 Lua（预占、归还、比较删除）；expire 模拟租期到期。 */
class FakeRedis {
  readonly values = new Map<string, string>();

  async set(key: string, value: string, options: { condition: string }): Promise<string | null> {
    expect(options.condition).toBe('NX');
    if (this.values.has(key)) {
      return null;
    }
    this.values.set(key, value);
    return 'OK';
  }

  async eval(script: string, options: { keys: string[]; arguments: string[] }): Promise<unknown> {
    const [key] = options.keys;
    const count = Number(this.values.get(key) ?? '0');
    if (script === RESERVE_SCRIPT) {
      if (count + 1 > Number(options.arguments[0])) {
        return 0;
      }
      this.values.set(key, String(count + 1));
      return 1;
    }
    if (script === RELEASE_SCRIPT) {
      if (count > 0) {
        this.values.set(key, String(count - 1));
      }
      return 0;
    }
    // 比较删除
    if (this.values.get(key) === options.arguments[0]) {
      this.values.delete(key);
      return 1;
    }
    return 0;
  }

  expire(key: string): void {
    this.values.delete(key);
  }
}

/** 一个数据库会话：GET_LOCK 与 RELEASE_LOCK 按 MySQL 语义在 owners 里登记，manager 用来确认签发的读写走的是哪个会话。 */
class FakeSession {
  released = false;
  readonly manager: EntityManager;
  readonly statements: string[] = [];

  constructor(
    readonly db: FakeDb,
    readonly id: number,
  ) {
    this.manager = { session: id } as unknown as EntityManager;
  }

  async query(sql: string, parameters: unknown[]): Promise<unknown> {
    this.statements.push(sql);
    const name = parameters[0] as string;
    if (sql.startsWith('SELECT GET_LOCK(')) {
      if (this.db.getLockError !== null) {
        throw this.db.getLockError;
      }
      const owner = this.db.owners.get(name);
      if (owner !== undefined && owner !== this.id) {
        return [{ locked: 0 }];
      }
      this.db.owners.set(name, this.id);
      return [{ locked: 1 }];
    }
    if (sql.startsWith('SELECT RELEASE_LOCK(')) {
      if (this.db.releaseLockError !== null) {
        throw this.db.releaseLockError;
      }
      if (this.db.owners.get(name) === this.id) {
        this.db.owners.delete(name);
      }
      return [{}];
    }
    throw new Error(`未预期的语句 ${sql}`);
  }

  async release(): Promise<void> {
    expect(this.released).toBe(false);
    this.released = true;
  }
}

class FakeDb {
  readonly owners = new Map<string, number>();
  readonly sessions: FakeSession[] = [];
  getLockError: Error | null = null;
  releaseLockError: Error | null = null;

  createQueryRunner(): FakeSession {
    const session = new FakeSession(this, this.sessions.length + 1);
    this.sessions.push(session);
    return session;
  }
}

/** 验证码表：selectLastCode 可以被挡住（模拟慢查询），记下每次读写所用的会话。 */
class FakeRepository {
  readonly rows: SmsCode[] = [];
  readonly reads: unknown[] = [];
  readonly writes: unknown[] = [];
  insertError: Error | null = null;
  private gate: Promise<void> | null = null;
  private openGate: (() => void) | null = null;
  blockedReads = 0;

  block(): void {
    this.gate = new Promise((resolve) => {
      this.openGate = resolve;
    });
  }

  open(): void {
    this.openGate?.();
    this.gate = null;
  }

  async selectLastCode(manager: EntityManager, _clock: ZoneClock, mobile: string, scene: number | null): Promise<SmsCode | null> {
    this.reads.push(manager);
    if (this.gate !== null) {
      this.blockedReads++;
      await this.gate;
    }
    const matched = this.rows.filter((row) => row.mobile === mobile && (scene === null || row.scene === scene));
    return matched.at(-1) ?? null;
  }

  async insertCode(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    this.writes.push(manager);
    if (this.insertError !== null) {
      throw this.insertError;
    }
    const id = BigInt(this.rows.length + 1);
    this.rows.push({
      id,
      mobile: values.mobile as string,
      code: values.code as string,
      scene: values.scene as number,
      createIp: values.create_ip as string,
      todayIndex: values.today_index as number,
      used: 0,
      tenantId: values.tenant_id as bigint,
      createTime: new Date(),
    });
    return id;
  }
}

function setup() {
  const redis = new FakeRedis();
  const db = new FakeDb();
  const repository = new FakeRepository();
  const sent: string[] = [];
  const sms = {
    sendSingleSms: async (_operator: unknown, mobile: string) => {
      sent.push(mobile);
      return 1n;
    },
  };
  const service = new SmsCodeService(
    db as unknown as DataSource,
    repository as unknown as SmsRepository,
    sms as unknown as SmsService,
    redis as unknown as RedisClient,
    new ZoneClock('Asia/Shanghai'),
    defaultSmsCodeConfig(),
  );
  const send = (ip = '10.0.0.1'): Promise<void> => service.sendSmsCode(TenantScope.of(1n), null, MOBILE, 1, ip);
  return { redis, db, repository, sent, send };
}

async function errorCode(promise: Promise<unknown>): Promise<number> {
  try {
    await promise;
  } catch (error) {
    expect(error).toBeInstanceOf(ServiceException);
    return (error as ServiceException).code;
  }
  throw new Error('应当失败');
}

/** 等到 predicate 成立（假仓储里的 Promise 链需要几轮微任务）。 */
async function until(predicate: () => boolean): Promise<void> {
  for (let i = 0; i < 1000 && !predicate(); i++) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  expect(predicate()).toBe(true);
}

describe('短信验证码签发锁', () => {
  it('锁名与 Redis 键同名，超过 64 个字符时取摘要', () => {
    expect(sendLockDbName(MOBILE)).toBe(LOCK_KEY);
    const long = sendLockDbName('9'.repeat(60));
    expect(long).toMatch(/^sha256:[0-9a-f]{57}$/);
    expect(long).not.toBe(sendLockDbName('9'.repeat(61)));
  });

  it('签发的读与写都在持有数据库锁的会话上执行，结束后释放数据库锁、归还连接、删除 Redis 键', async () => {
    const { redis, db, repository, sent, send } = setup();
    await send();
    expect(db.sessions).toHaveLength(1);
    const [session] = db.sessions;
    expect(session.statements).toEqual(['SELECT GET_LOCK(?, 0) AS locked', 'SELECT RELEASE_LOCK(?)']);
    expect(repository.reads).toEqual([session.manager]);
    expect(repository.writes).toEqual([session.manager]);
    expect(session.released).toBe(true);
    expect(db.owners.size).toBe(0);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.rows.map((row) => row.todayIndex)).toEqual([1]);
    expect(sent).toEqual([MOBILE]);
  });

  it('Redis 租期在读库时到期：后来者拿到 Redis 锁也取不到数据库锁，报发送过快且不占额度；只签发一条', async () => {
    const { redis, db, repository, sent, send } = setup();
    repository.block();
    const first = send('10.0.0.1');
    await until(() => repository.blockedReads === 1);
    redis.expire(LOCK_KEY);

    expect(await errorCode(send('10.0.0.2'))).toBe(ErrorCodes.SMS_CODE_SEND_TOO_FAST.code);
    const second = db.sessions[1];
    expect(second.statements).toEqual(['SELECT GET_LOCK(?, 0) AS locked']);
    expect(second.released).toBe(true);
    // 后来者删掉了自己拿到的 Redis 键，没有读库、写库，也没有占 IP 额度
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.reads).toHaveLength(1);
    expect([...redis.values.keys()].some((key) => key.includes('10.0.0.2'))).toBe(false);

    repository.open();
    await first;
    expect(repository.rows).toHaveLength(1);
    expect(sent).toEqual([MOBILE]);
    expect(db.owners.size).toBe(0);
    expect(db.sessions.every((session) => session.released)).toBe(true);

    // 释放后再来的请求取得到锁，读到已提交的那条，按发送间隔拒绝
    expect(await errorCode(send('10.0.0.3'))).toBe(ErrorCodes.SMS_CODE_SEND_TOO_FAST.code);
    expect(db.sessions[2].statements).toEqual(['SELECT GET_LOCK(?, 0) AS locked', 'SELECT RELEASE_LOCK(?)']);
    expect(repository.rows).toHaveLength(1);
  });

  it('取数据库锁出错时归还连接、删除 Redis 键并抛出原错误，不读写验证码', async () => {
    const { redis, db, repository, sent, send } = setup();
    db.getLockError = new Error('connect ECONNREFUSED');
    await expect(send()).rejects.toThrow('connect ECONNREFUSED');
    expect(db.sessions[0].released).toBe(true);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.reads).toHaveLength(0);
    expect(sent).toHaveLength(0);
  });

  it('写库失败时同样释放数据库锁、归还连接、删除 Redis 键', async () => {
    const { redis, db, repository, sent, send } = setup();
    repository.insertError = new Error('写库失败');
    await expect(send()).rejects.toThrow('写库失败');
    expect(db.sessions[0].statements.at(-1)).toBe('SELECT RELEASE_LOCK(?)');
    expect(db.sessions[0].released).toBe(true);
    expect(db.owners.size).toBe(0);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(sent).toHaveLength(0);
  });

  it('释放数据库锁失败只记警告：连接照常归还、Redis 键删除，已写入的验证码照常发送', async () => {
    const { redis, db, repository, sent, send } = setup();
    db.releaseLockError = new Error('Connection lost');
    await send();
    expect(db.sessions[0].released).toBe(true);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.rows).toHaveLength(1);
    expect(sent).toEqual([MOBILE]);
  });
});
