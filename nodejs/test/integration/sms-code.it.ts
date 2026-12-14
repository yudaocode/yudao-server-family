/**
 * 短信验证码签发在 Redis 租期之外的互斥（真 MySQL、真 Redis）：另一个会话 LOCK TABLES 挡住验证码表，使第一次签发停在读库，
 * 期间删掉 Redis 签发锁（等同 10 秒租期到期），第二次签发拿到 Redis 锁后取不到 MySQL 会话锁、报发送过快；放开后只写入、只发送
 * 一条。只写、删本轮随机手机号的验证码行，短信发送用记录调用的替身。
 */
import { randomInt } from 'node:crypto';

import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { DataSource } from 'typeorm';

import { ServiceException } from '../../src/framework/exception/service-exception.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { ErrorCodes } from '../../src/system/error-code.js';
import { defaultSmsCodeConfig } from '../../src/system/sms/sms-code.config.js';
import { sendLockDbName, SmsCodeService } from '../../src/system/sms/sms-code.service.js';
import { SmsRepository } from '../../src/system/sms/sms.repository.js';
import type { SmsService } from '../../src/system/sms/sms.service.js';
import { clock, connect, disconnect } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };

beforeAll(async () => {
  resources = await connect();
});

afterAll(async () => {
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

describe('短信验证码签发（真 MySQL、真 Redis）', () => {
  it('Redis 租期在读库期间失效：后来者报发送过快，只签发一条', { timeout: 60_000 }, async () => {
    const { dataSource, redis } = resources;
    const mobile = `139${String(randomInt(0, 100_000_000)).padStart(8, '0')}`;
    const sent: string[] = [];
    const sms = {
      sendSingleSms: async (_operator: unknown, target: string) => {
        sent.push(target);
        return 1n;
      },
    };
    const service = new SmsCodeService(
      dataSource,
      new SmsRepository(),
      sms as unknown as SmsService,
      redis,
      clock,
      defaultSmsCodeConfig(),
    );
    const send = (ip: string): Promise<void> => service.sendSmsCode(TenantScope.of(1n), null, mobile, 1, ip);
    const blocker = dataSource.createQueryRunner();
    try {
      await blocker.query('LOCK TABLES system_sms_code WRITE');
      const first = send(`10.9.${randomInt(0, 256)}.1`);
      first.catch(() => undefined);
      // 第一次签发取到 MySQL 会话锁后停在读验证码表
      const deadline = Date.now() + 30_000;
      while (true) {
        const [row] = (await dataSource.query('SELECT IS_USED_LOCK(?) AS owner', [sendLockDbName(mobile)])) as { owner: unknown }[];
        if (row.owner !== null) {
          break;
        }
        expect(Date.now()).toBeLessThan(deadline);
        await new Promise((resolve) => setTimeout(resolve, 50));
      }
      expect(await settled(first, 300)).toBe(false);
      await redis.del(`sms_code_send_lock:${mobile}`);

      const second = errorCode(send(`10.9.${randomInt(0, 256)}.2`));
      // 修订前后来者会同样停在读库，表锁放开后再写入第二条
      const secondDone = await settled(second, 10_000);
      await blocker.query('UNLOCK TABLES');
      expect(secondDone).toBe(true);
      expect(await second).toBe(ErrorCodes.SMS_CODE_SEND_TOO_FAST.code);

      await first;
      const rows = (await dataSource.query('SELECT today_index FROM system_sms_code WHERE mobile = ?', [mobile])) as {
        today_index: number;
      }[];
      expect(rows.map((row) => Number(row.today_index))).toEqual([1]);
      expect(sent).toEqual([mobile]);
      const [lock] = (await dataSource.query('SELECT IS_USED_LOCK(?) AS owner', [sendLockDbName(mobile)])) as { owner: unknown }[];
      expect(lock.owner).toBeNull();
      expect(await redis.get(`sms_code_send_lock:${mobile}`)).toBeNull();
    } finally {
      await blocker.query('UNLOCK TABLES').catch(() => undefined);
      await blocker.release();
      await dataSource.query('DELETE FROM system_sms_code WHERE mobile = ?', [mobile]);
    }
  });
});
