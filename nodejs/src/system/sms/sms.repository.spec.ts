import { describe, expect, it } from 'vitest';
import type { EntityManager } from 'typeorm';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { SMS_SEND_LOCK_NAME_SQL, SmsRepository } from './sms.repository.js';

/** 只回放一行结果的 manager，记下语句与参数。 */
function manager(row: Record<string, unknown> | undefined) {
  const calls: { sql: string; parameters: unknown[] | undefined }[] = [];
  const fake = {
    connection: { options: { type: 'mysql' } },
    query: async (sql: string, parameters?: unknown[]) => {
      calls.push({ sql, parameters });
      return row === undefined ? [] : [row];
    },
  } as unknown as EntityManager;
  return { fake, calls };
}

describe('短信签发锁的语句与结果', () => {
  it('锁名由服务端按库名与手机号计算，手机号作为绑定参数', async () => {
    const { fake, calls } = manager({ locked: 1 });
    await new SmsRepository().tryLockMobile(fake, '13800138000');
    expect(calls).toEqual([{ sql: `SELECT GET_LOCK(${SMS_SEND_LOCK_NAME_SQL}, 0) AS locked`, parameters: ['13800138000'] }]);
    expect(SMS_SEND_LOCK_NAME_SQL).toContain('DATABASE()');
  });

  it.each([
    [1, true],
    ['1', true],
    [1n, true],
    [0, false],
    ['0', false],
  ])('GET_LOCK 返回 %s：%s', async (value, expected) => {
    expect(await new SmsRepository().tryLockMobile(manager({ locked: value }).fake, '13800138000')).toBe(expected);
  });

  it.each([null, undefined, 2, 'x'])('GET_LOCK 返回 %s：系统异常，消息不带手机号', async (value) => {
    const row = value === undefined ? undefined : { locked: value };
    const error = await new SmsRepository().tryLockMobile(manager(row).fake, '13800138000').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(SystemError);
    expect((error as Error).message).not.toContain('13800138000');
  });

  it.each([
    [1, 1],
    ['1', 1],
    ['0', 0],
    [2, 2],
    [null, null],
    ['x', null],
    [undefined, null],
  ])('RELEASE_ALL_LOCKS 返回 %s：%s', async (value, expected) => {
    const { fake, calls } = manager(value === undefined ? undefined : { released: value });
    expect(await new SmsRepository().releaseSessionLocks(fake)).toBe(expected);
    expect(calls[0].sql).toBe('SELECT RELEASE_ALL_LOCKS() AS released');
  });
});

describe('识别 OceanBase', () => {
  it.each([
    ['5.7.25-OceanBase_CE-v4.4.2.0', true],
    ['8.4.3', false],
    ['11.4.2-MariaDB', false],
  ])('VERSION() 为 %s：%s', async (version, expected) => {
    expect(await new SmsRepository().isOceanBase(manager({ version }).fake)).toBe(expected);
  });

  it.each(['postgres', 'mssql'])('%s 不查版本', async (type) => {
    const fake = { connection: { options: { type } }, query: () => Promise.reject(new Error('不应查询')) } as unknown as EntityManager;
    expect(await new SmsRepository().isOceanBase(fake)).toBe(false);
  });
});

describe('SQL Server 的短信签发锁（事务级应用锁）', () => {
  const sqlServer = (locked: unknown): EntityManager =>
    ({ connection: { options: { type: 'mssql' } }, query: async () => [{ locked }] }) as unknown as EntityManager;

  it.each([
    [0, true],
    [1, true],
    [-1, false],
  ])('sp_getapplock 返回 %s：%s', async (value, expected) => {
    expect(await new SmsRepository().tryLockMobile(sqlServer(value), '13800138000')).toBe(expected);
  });

  it.each([-2, -3, -999, null])('sp_getapplock 返回 %s：系统异常，消息不带手机号', async (value) => {
    const error = await new SmsRepository().tryLockMobile(sqlServer(value), '13800138000').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(SystemError);
    expect((error as Error).message).not.toContain('13800138000');
  });
});

/** PostgreSQL 连接的 manager：按顺序回放每条语句的结果行。 */
function pgManager(results: unknown[][], version = '16.0') {
  const calls: { sql: string; parameters: unknown[] | undefined }[] = [];
  const fake = {
    connection: { options: { type: 'postgres' }, driver: { version } },
    query: async (sql: string, parameters?: unknown[]) => {
      calls.push({ sql, parameters });
      return results[calls.length - 1] ?? [];
    },
  } as unknown as EntityManager;
  return { fake, calls };
}

describe('PostgreSQL 的短信签发锁（会话级 advisory 锁）', () => {
  it('锁键为锁名的 64 位哈希，手机号作为绑定参数；pg 返回 boolean', async () => {
    for (const locked of [true, false]) {
      const { fake, calls } = pgManager([[{ locked }]]);
      expect(await new SmsRepository().tryLockMobile(fake, '13800138000')).toBe(locked);
      expect(calls).toEqual([
        {
          sql: "SELECT pg_try_advisory_lock(hashtextextended('yudao:sms_code_send:' || CAST($1 AS VARCHAR), 0)) AS locked",
          parameters: ['13800138000'],
        },
      ]);
    }
  });

  it.each(['(openGauss 5.0.0 build )', '(MogDB 5.0.0 build 503a9ef7) compiled',
    'GaussDB (GaussDB Kernel 507.0.T1 build abc)', '(Vastbase 2.2.15)'])('%s 使用锁名 MD5 的前 64 位，手机号仍作绑定参数', async (version) => {
    const { fake, calls } = pgManager([[{ locked: true }]], version);
    expect(await new SmsRepository().tryLockMobile(fake, '13800138000')).toBe(true);
    expect(calls).toEqual([
      {
        sql: "SELECT pg_try_advisory_lock(('x' || substr(md5('yudao:sms_code_send:' || CAST($1 AS VARCHAR)), 1, 16))::bit(64)::bigint) AS locked",
        parameters: ['13800138000'],
      },
    ]);
  });

  it.each([null, 1, 't', undefined])('返回 %s：系统异常，消息不带手机号', async (value) => {
    const { fake } = pgManager([value === undefined ? [] : [{ locked: value }]]);
    const error = await new SmsRepository().tryLockMobile(fake, '13800138000').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(SystemError);
    expect((error as Error).message).not.toContain('13800138000');
  });

  it.each([
    ['1', 1],
    ['0', 0],
    ['2', 2],
    [null, null],
  ])('先数会话持有的 advisory 锁（%s）再全部释放：%s', async (held, expected) => {
    const { fake, calls } = pgManager([[{ held }], [{}]]);
    expect(await new SmsRepository().releaseSessionLocks(fake)).toBe(expected);
    expect(calls.map((call) => call.sql)).toEqual([
      "SELECT COUNT(*) AS held FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted",
      'SELECT pg_advisory_unlock_all()',
    ]);
  });
});
