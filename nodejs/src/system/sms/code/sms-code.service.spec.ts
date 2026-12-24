import 'reflect-metadata';

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type DataSource, type EntityManager, QueryFailedError } from 'typeorm';

import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { ServiceException, SystemError } from '../../../framework/common/exception/service-exception.js';
import { serializeError } from '../../../framework/common/exception/error-serializer.js';
import type * as LoggerModule from '../../../framework/config/logger.js';
import type { RedisClient } from '../../../framework/redis/redis.js';
import { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import { ErrorCodes } from '../../enums/error-code.js';
import { defaultSmsCodeConfig, type SmsCodeConfig } from './sms-code.config.js';
import { RELEASE_SCRIPT, RESERVE_SCRIPT, SmsCodeService } from './sms-code.service.js';
import { type SmsCode, SmsRepository } from '../sms.repository.js';
import type { SmsService } from '../sms.service.js';

/** 模块日志器换成记录器，断言写出的字段（err 经真实的 serializeError）不带手机号。 */
const logs = vi.hoisted(() => [] as { level: string; fields: Record<string, unknown>; message: string }[]);
vi.mock('../../../framework/config/logger.js', async (importOriginal) => {
  const actual = await importOriginal<typeof LoggerModule>();
  const record =
    (level: string) =>
    (fields: object, message: string): void => {
      logs.push({ level, fields: fields as Record<string, unknown>, message });
    };
  return { ...actual, getLogger: () => ({ debug: record('debug'), info: record('info'), warn: record('warn'), error: record('error') }) };
});

const MOBILE = '13800138000';
const LOCK_KEY = `sms_code_send_lock:${MOBILE}`;

/** 内存版 Redis：SET NX PX、三段签发用的 Lua（预占、归还、比较删除）；expire 模拟租期到期。 */
class FakeRedis {
  readonly values = new Map<string, string>();
  unlockError: Error | null = null;
  getError: Error | null = null;

  async get(key: string): Promise<string | null> {
    if (this.getError !== null) {
      throw this.getError;
    }
    return this.values.get(key) ?? null;
  }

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
    if (this.unlockError !== null) {
      throw this.unlockError;
    }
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

/** 受控的 MySQL 行为：命名锁按会话登记（同一会话可重入），以及注入的语句错误与结果。 */
class FakeDb {
  /** 锁名（这里用手机号）→ 持有的会话与重入次数。 */
  readonly owners = new Map<string, { session: FakeSession; count: number }>();
  readonly sessions: FakeSession[] = [];
  /** 结果以 mysql2 bigNumberStrings 的数字文本给出。 */
  textResults = false;
  connectError: Error | null = null;
  getLockError: Error | null = null;
  /** 服务端已经取到锁，响应丢失（语句报错返回）。 */
  getLockAcquiredBeforeError = false;
  getLockNull = false;
  /** 服务端取到锁后连接不再应答（mysql2 关闭连接时也不通知进行中的语句，Promise 永不结束）。 */
  getLockHang = false;
  /** RELEASE_ALL_LOCKS 发出后连接不再应答，锁还在。 */
  releaseHang = false;
  /** 非致命的语句错误：会话还在、锁还在。 */
  releaseError: Error | null = null;
  /** RELEASE_ALL_LOCKS 返回异常值且不释放。 */
  releaseResult: unknown = undefined;
  destroyError: Error | null = null;
  version = '8.4.3';
  /** OceanBase：已经分配过的锁名。首次并发 GET_LOCK 同一名字的会话都得到 1，只有一个真正持有。 */
  private readonly allocated = new Set<string>();
  /** 连接池已满：取连接排队，直到 openPool。 */
  private pool: Promise<void> = Promise.resolve();
  openPool: () => void = () => undefined;

  readonly options = { type: 'mysql' };

  exhaustPool(): void {
    this.pool = new Promise((resolve) => {
      this.openPool = resolve;
    });
  }

  waitForPool(): Promise<void> {
    return this.pool;
  }

  /** OceanBase 首次分配锁名：执行期间到达的同名请求也都当作首次。返回是否属于首次。 */
  async allocate(name: string): Promise<boolean> {
    if (!this.version.includes('OceanBase') || this.allocated.has(name)) {
      return false;
    }
    await new Promise((resolve) => setImmediate(resolve));
    this.allocated.add(name);
    return true;
  }

  createQueryRunner(): FakeSession {
    const session = new FakeSession(this, this.sessions.length + 1);
    this.sessions.push(session);
    return session;
  }

  locksOf(session: FakeSession): string[] {
    return [...this.owners].filter(([, owner]) => owner.session === session).map(([name]) => name);
  }

  dropLocksOf(session: FakeSession): number {
    let count = 0;
    for (const name of this.locksOf(session)) {
      count += this.owners.get(name)?.count ?? 0;
      this.owners.delete(name);
    }
    return count;
  }

  result(value: number | null): unknown {
    return this.textResults && value !== null ? String(value) : value;
  }
}

/** 一个 QueryRunner 与它的物理连接：release 时如果会话还持有命名锁就记下来（连接带着锁回到连接池）。 */
class FakeSession {
  readonly statements: string[] = [];
  readonly manager: EntityManager;
  released = false;
  destroyed = false;
  heldWhenPooled: string[] = [];

  constructor(
    readonly db: FakeDb,
    readonly id: number,
  ) {
    this.manager = {
      session: id,
      connection: { options: { type: 'mysql' } },
      query: (sql: string, parameters?: unknown[]) => this.query(sql, parameters ?? []),
    } as unknown as EntityManager;
  }

  async connect(): Promise<unknown> {
    if (this.db.connectError !== null) {
      throw this.db.connectError;
    }
    await this.db.waitForPool();
    return {
      destroy: () => {
        if (this.db.destroyError !== null) {
          throw this.db.destroyError;
        }
        this.destroyed = true;
        this.db.dropLocksOf(this);
      },
    };
  }

  async release(): Promise<void> {
    expect(this.released).toBe(false);
    this.released = true;
    if (!this.destroyed) {
      this.heldWhenPooled = this.db.locksOf(this);
    }
  }

  private async query(sql: string, parameters: unknown[]): Promise<unknown> {
    const db = this.db;
    if (sql.startsWith('SELECT GET_LOCK(')) {
      this.statements.push('GET_LOCK');
      expect(sql).toContain('DATABASE()');
      const name = parameters[0] as string;
      if (db.getLockError !== null && !db.getLockAcquiredBeforeError) {
        throw db.getLockError;
      }
      if (db.getLockNull) {
        return [{ locked: null }];
      }
      const first = await db.allocate(name);
      const owner = db.owners.get(name);
      if (owner !== undefined && owner.session !== this) {
        if (first) {
          return [{ locked: db.result(1) }];
        }
        return [{ locked: db.result(0) }];
      }
      db.owners.set(name, { session: this, count: (owner?.count ?? 0) + 1 });
      if (db.getLockHang) {
        return new Promise<never>(() => undefined);
      }
      if (db.getLockError !== null) {
        throw db.getLockError;
      }
      return [{ locked: db.result(1) }];
    }
    if (sql === 'SELECT RELEASE_ALL_LOCKS() AS released') {
      this.statements.push('RELEASE_ALL_LOCKS');
      if (db.releaseHang) {
        return new Promise<never>(() => undefined);
      }
      if (db.releaseError !== null) {
        throw db.releaseError;
      }
      if (db.releaseResult !== undefined) {
        return [{ released: db.releaseResult }];
      }
      return [{ released: db.result(db.dropLocksOf(this)) }];
    }
    if (sql === 'SELECT VERSION() AS version') {
      this.statements.push('VERSION');
      return [{ version: db.version }];
    }
    throw new Error(`未预期的语句 ${sql}`);
  }
}

/** 验证码表：selectLastCode 可以被挡住（模拟慢查询），记下每次读写所用的会话；锁语句交给真实的 SmsRepository 解析结果。 */
class FakeRepository {
  readonly rows: SmsCode[] = [];
  readonly reads: unknown[] = [];
  readonly writes: unknown[] = [];
  insertError: Error | null = null;
  private readonly real = new SmsRepository();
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

  tryLockMobile(manager: EntityManager, mobile: string): Promise<boolean> {
    return this.real.tryLockMobile(manager, mobile);
  }

  releaseSessionLocks(manager: EntityManager): Promise<number | null> {
    return this.real.releaseSessionLocks(manager);
  }

  isOceanBase(manager: EntityManager): Promise<boolean> {
    return this.real.isOceanBase(manager);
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

function setup(config: Partial<SmsCodeConfig> = {}) {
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
    { ...defaultSmsCodeConfig(), ...config },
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

async function failure(promise: Promise<unknown>): Promise<unknown> {
  try {
    await promise;
  } catch (error) {
    return error;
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

const bigintSafe = (_key: string, value: unknown): unknown => (typeof value === 'bigint' ? value.toString() : value);

/** 日志按真实序列化器展开后的全文。 */
function renderedLogs(): string {
  return logs
    .map((entry) => JSON.stringify({ msg: entry.message, ...entry.fields, err: entry.fields.err === undefined ? undefined : serializeError(entry.fields.err) }, bigintSafe))
    .join('\n');
}

/** mysql2 的语句错误经 TypeORM 包装：消息、SQL 与绑定值都带手机号。 */
function statementError(code: string, errno: number): QueryFailedError {
  const driverError = Object.assign(new Error(`${code} near '${MOBILE}'`), {
    code,
    errno,
    sqlState: 'HY000',
    sqlMessage: `${code} near '${MOBILE}'`,
    sql: `SELECT GET_LOCK('${MOBILE}', 0)`,
  });
  return new QueryFailedError('SELECT ?', [MOBILE], driverError);
}

/** 会话的连接没有带着命名锁回到连接池。 */
function expectNoLockPooled(db: FakeDb): void {
  for (const session of db.sessions) {
    expect(session.released).toBe(true);
    expect(session.heldWhenPooled).toEqual([]);
  }
  expect(db.owners.size).toBe(0);
}

beforeEach(() => {
  logs.length = 0;
});

describe('短信验证码签发锁', () => {
  it.each([false, true])('签发的读与写都在持锁会话上执行，确认释放后才归还连接（结果为数字文本：%s）', async (textResults) => {
    const { redis, db, repository, sent, send } = setup();
    db.textResults = textResults;
    await send();
    expect(db.sessions).toHaveLength(1);
    const [session] = db.sessions;
    expect(session.statements).toEqual(['GET_LOCK', 'RELEASE_ALL_LOCKS']);
    expect(repository.reads).toEqual([session.manager]);
    expect(repository.writes).toEqual([session.manager]);
    expect(session.destroyed).toBe(false);
    expectNoLockPooled(db);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.rows.map((row) => row.todayIndex)).toEqual([1]);
    expect(sent).toEqual([MOBILE]);
    expect(logs).toEqual([]);
  });

  it('Redis 租期在读库时到期：后来者 GET_LOCK 得 0，报发送过快、归还连接且不占额度；只签发一条', async () => {
    const { redis, db, repository, sent, send } = setup();
    repository.block();
    const first = send('10.0.0.1');
    await until(() => repository.blockedReads === 1);
    redis.expire(LOCK_KEY);

    expect(await errorCode(send('10.0.0.2'))).toBe(ErrorCodes.SMS_CODE_SEND_TOO_FAST.code);
    const second = db.sessions[1];
    expect(second.statements).toEqual(['GET_LOCK']);
    expect(second.released).toBe(true);
    expect(second.destroyed).toBe(false);
    // 后来者删掉了自己拿到的 Redis 键，没有读库、写库，也没有占 IP 额度
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.reads).toHaveLength(1);
    expect([...redis.values.keys()].some((key) => key.includes('10.0.0.2'))).toBe(false);

    repository.open();
    await first;
    expect(repository.rows).toHaveLength(1);
    expect(sent).toEqual([MOBILE]);
    expectNoLockPooled(db);

    // 释放后再来的请求取得到锁，读到已提交的那条，按发送间隔拒绝
    expect(await errorCode(send('10.0.0.3'))).toBe(ErrorCodes.SMS_CODE_SEND_TOO_FAST.code);
    expect(db.sessions[2].statements).toEqual(['GET_LOCK', 'RELEASE_ALL_LOCKS']);
    expect(repository.rows).toHaveLength(1);
  });

  it('GET_LOCK 返回 NULL：按系统异常失败（不是发送过快），废弃连接、删除 Redis 键，不读写；恢复后重试照常签发', async () => {
    const { redis, db, repository, sent, send } = setup();
    db.getLockNull = true;
    const error = await failure(send());
    expect(error).toBeInstanceOf(SystemError);
    expect(error).not.toBeInstanceOf(ServiceException);
    expect(JSON.stringify(serializeError(error))).not.toContain(MOBILE);
    expect(db.sessions[0].destroyed).toBe(true);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.reads).toHaveLength(0);
    expect(sent).toHaveLength(0);

    db.getLockNull = false;
    await send();
    expect(sent).toEqual([MOBILE]);
    expectNoLockPooled(db);
    expect(renderedLogs()).not.toContain(MOBILE);
  });

  it('GET_LOCK 已在服务端取到而响应以语句错误返回：原错误抛出、废弃连接收回锁；重试照常签发', async () => {
    const { redis, db, repository, sent, send } = setup();
    db.getLockError = statementError('ER_QUERY_INTERRUPTED', 1317);
    db.getLockAcquiredBeforeError = true;
    expect(await failure(send())).toBe(db.getLockError);
    expect(db.sessions[0].destroyed).toBe(true);
    expectNoLockPooled(db);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.reads).toHaveLength(0);

    db.getLockError = null;
    db.getLockAcquiredBeforeError = false;
    await send();
    expect(repository.rows).toHaveLength(1);
    expect(sent).toEqual([MOBILE]);
    expectNoLockPooled(db);
  });

  it('取不到池连接：抛出原错误、删除 Redis 键，不发语句', async () => {
    const { redis, db, sent, send } = setup();
    db.connectError = new Error('Pool is closed.');
    await expect(send()).rejects.toThrow('Pool is closed.');
    expect(db.sessions[0].statements).toEqual([]);
    expect(db.sessions[0].released).toBe(true);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(sent).toHaveLength(0);
  });

  it('写库失败时释放数据库锁、归还连接、删除 Redis 键，抛出写库的错误', async () => {
    const { redis, db, repository, sent, send } = setup();
    repository.insertError = new Error('写库失败');
    await expect(send()).rejects.toThrow('写库失败');
    expect(db.sessions[0].statements).toEqual(['GET_LOCK', 'RELEASE_ALL_LOCKS']);
    expect(db.sessions[0].destroyed).toBe(false);
    expectNoLockPooled(db);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(sent).toHaveLength(0);
  });

  it('释放语句报非致命错误（会话与锁都还在）：废弃连接收回锁，已写入的验证码照常发送，日志不带手机号；之后重试照常签发', async () => {
    const { redis, db, repository, sent, send } = setup({ sendFrequencyMs: 0 });
    db.releaseError = statementError('ER_QUERY_INTERRUPTED', 1317);
    await send();
    expect(db.sessions[0].destroyed).toBe(true);
    expectNoLockPooled(db);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.rows).toHaveLength(1);
    expect(sent).toEqual([MOBILE]);
    expect(logs.map((entry) => entry.message)).toEqual(['[createSmsCode][释放签发的数据库锁失败，废弃连接]']);
    expect(renderedLogs()).toContain('ER_QUERY_INTERRUPTED');
    expect(renderedLogs()).not.toContain(MOBILE);

    db.releaseError = null;
    await send();
    expect(repository.rows.map((row) => row.todayIndex)).toEqual([1, 2]);
    expect(sent).toEqual([MOBILE, MOBILE]);
    expect(db.sessions[1].destroyed).toBe(false);
    expectNoLockPooled(db);
  });

  it.each([0, 2, null, 'x'])('RELEASE_ALL_LOCKS 返回 %s：不确认干净，废弃连接，照常发送', async (value) => {
    const { db, sent, send } = setup();
    db.releaseResult = value;
    await send();
    expect(db.sessions[0].destroyed).toBe(true);
    expectNoLockPooled(db);
    expect(sent).toEqual([MOBILE]);
    expect(logs.map((entry) => entry.message)).toEqual(['[createSmsCode][释放签发的数据库锁个数异常，废弃连接]']);
  });

  it('废弃连接本身失败、删除 Redis 键失败：只记警告，已写入的验证码照常发送', async () => {
    const { redis, db, sent, send } = setup();
    db.releaseError = statementError('ER_QUERY_INTERRUPTED', 1317);
    db.destroyError = new Error('socket already closed');
    redis.unlockError = new Error('Redis 超时');
    await send();
    expect(db.sessions[0].released).toBe(true);
    expect(sent).toEqual([MOBILE]);
    expect(logs.map((entry) => entry.message)).toEqual([
      '[createSmsCode][释放签发的数据库锁失败，废弃连接]',
      '[createSmsCode][废弃数据库连接失败]',
      '[createSmsCode][释放签发锁失败]',
    ]);
    expect(renderedLogs()).not.toContain(MOBILE);
  });
});

describe('等连接超过 Redis 租期后才取数据库锁', () => {
  const OCEAN_BASE = '5.7.25-OceanBase_CE-v4.4.2.0';

  it('OceanBase 首次并发 GET_LOCK 都返回 1：租期已失的一方按发送过快拒绝，只签发一条', async () => {
    const { redis, db, repository, sent, send } = setup();
    db.version = OCEAN_BASE;
    db.exhaustPool();
    const first = send('10.0.0.1');
    await until(() => db.sessions.length === 1);
    redis.expire(LOCK_KEY);
    const second = send('10.0.0.2');
    await until(() => db.sessions.length === 2);
    const results = Promise.allSettled([first, second]);
    // 取到锁的都停在读库，放开后各自读到「没有上一条」
    repository.block();
    db.openPool();
    await until(() => repository.blockedReads > 0);
    for (let i = 0; i < 10; i++) {
      await new Promise((resolve) => setImmediate(resolve));
    }
    repository.open();

    const [lost, won] = await results;
    expect(db.sessions.map((session) => session.statements[0])).toEqual(['GET_LOCK', 'GET_LOCK']);
    expect(repository.rows.map((row) => row.createIp)).toEqual(['10.0.0.2']);
    expect(sent).toEqual([MOBILE]);
    expect(won.status).toBe('fulfilled');
    expect(lost).toMatchObject({ status: 'rejected', reason: { code: ErrorCodes.SMS_CODE_SEND_TOO_FAST.code } });
    // 被拒绝的一方不占 IP 额度
    expect([...redis.values.keys()].some((key) => key.includes('10.0.0.1'))).toBe(false);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expectNoLockPooled(db);
  });

  it('OceanBase 上租期已失：释放命名锁、归还连接，不读写；重试照常签发', async () => {
    const { redis, db, repository, sent, send } = setup();
    db.version = OCEAN_BASE;
    db.exhaustPool();
    const first = send();
    await until(() => db.sessions.length === 1);
    redis.expire(LOCK_KEY);
    db.openPool();
    expect(await errorCode(first)).toBe(ErrorCodes.SMS_CODE_SEND_TOO_FAST.code);
    expect(db.sessions[0].statements).toEqual(['GET_LOCK', 'VERSION', 'RELEASE_ALL_LOCKS']);
    expect(db.sessions[0].destroyed).toBe(false);
    expect(repository.reads).toHaveLength(0);
    expectNoLockPooled(db);

    await send();
    expect(sent).toEqual([MOBILE]);
    expectNoLockPooled(db);
  });

  it('MySQL 的 GET_LOCK 本身互斥：租期已失仍照常签发', async () => {
    const { redis, db, repository, sent, send } = setup();
    db.exhaustPool();
    const first = send();
    await until(() => db.sessions.length === 1);
    redis.expire(LOCK_KEY);
    db.openPool();
    await first;
    expect(repository.rows).toHaveLength(1);
    expect(sent).toEqual([MOBILE]);
    expectNoLockPooled(db);
  });

  it('确认租期时 Redis 报错：抛出原错误，废弃持锁连接，不读写', async () => {
    const { redis, db, repository, sent, send } = setup();
    redis.getError = new Error('Redis 超时');
    await expect(send()).rejects.toBe(redis.getError);
    expect(db.sessions[0].destroyed).toBe(true);
    expectNoLockPooled(db);
    expect(repository.reads).toHaveLength(0);
    expect(sent).toHaveLength(0);
  });
});

describe('短信验证码签发锁的语句时限（受控替身、小时限）', () => {
  it('写入后释放语句无响应：到期废弃持锁连接，已写入的验证码照常发送，日志不带手机号；之后重试照常签发', async () => {
    const { redis, db, repository, sent, send } = setup({ sendFrequencyMs: 0, lockStatementTimeoutMs: 20 });
    db.releaseHang = true;
    const started = Date.now();
    await send();
    expect(Date.now() - started).toBeLessThan(2_000);
    expect(db.sessions[0].statements).toEqual(['GET_LOCK', 'RELEASE_ALL_LOCKS']);
    expect(db.sessions[0].destroyed).toBe(true);
    expectNoLockPooled(db);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.rows).toHaveLength(1);
    expect(sent).toEqual([MOBILE]);
    expect(logs.map((entry) => entry.message)).toEqual(['[createSmsCode][释放签发的数据库锁超时，已废弃连接]']);
    expect(renderedLogs()).toContain('DbSessionTimeoutError');
    expect(renderedLogs()).not.toContain(MOBILE);

    db.releaseHang = false;
    await send();
    expect(repository.rows.map((row) => row.todayIndex)).toEqual([1, 2]);
    expect(sent).toEqual([MOBILE, MOBILE]);
    expect(db.sessions[1].destroyed).toBe(false);
    expectNoLockPooled(db);
  });

  it('GET_LOCK 已在服务端取到而连接无响应：到期按系统异常失败（不是发送过快），废弃连接收回锁、删除 Redis 键，不读写', async () => {
    const { redis, db, repository, sent, send } = setup({ lockStatementTimeoutMs: 20 });
    db.getLockHang = true;
    const error = await failure(send());
    expect(error).toBeInstanceOf(SystemError);
    expect(error).not.toBeInstanceOf(ServiceException);
    expect((error as Error).name).toBe('DbSessionTimeoutError');
    expect(db.sessions[0].destroyed).toBe(true);
    expectNoLockPooled(db);
    expect(redis.values.has(LOCK_KEY)).toBe(false);
    expect(repository.reads).toHaveLength(0);
    expect(sent).toHaveLength(0);

    db.getLockHang = false;
    await send();
    expect(repository.rows).toHaveLength(1);
    expect(sent).toEqual([MOBILE]);
    expectNoLockPooled(db);
  });
});
