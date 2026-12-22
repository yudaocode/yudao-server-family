/**
 * SQL Server 主库（scripts/integration.sh --db sqlserver）：取值映射、主键、批量清理、多选条件、表结构读取，以及以事务承载的短信签发锁
 * （sp_getapplock）。MySQL、PostgreSQL 的锁与会话用例在 sms-code.it.ts、db-session.it.ts。
 */
import { randomInt } from 'node:crypto';

import type { DataSource, EntityManager } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { ServiceException } from '../../src/framework/common/exception/service-exception.js';
import { cleanBefore } from '../../src/framework/db/clean.js';
import { insertAudit, insertRow } from '../../src/framework/db/columns.js';
import { createDataSource } from '../../src/framework/db/database.js';
import { findMissingSchema } from '../../src/framework/db/schema-check.js';
import { DbSession, DbSessionTimeoutError } from '../../src/framework/db/session.js';
import { jsonContainsIfPresent, lockRows } from '../../src/framework/db/where.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { MetaReader } from '../../src/infra/codegen/meta/meta.js';
import { isConnectionOk, openJdbc } from '../../src/infra/datasource/jdbc.js';
import { ErrorCodes } from '../../src/system/enums/error-code.js';
import { defaultSmsCodeConfig } from '../../src/system/sms/code/sms-code.config.js';
import { SmsCodeService } from '../../src/system/sms/code/sms-code.service.js';
import { SmsRepository } from '../../src/system/sms/sms.repository.js';
import type { SmsService } from '../../src/system/sms/sms.service.js';
import { clock, connect, connectPeerDatabase, disconnect, isSqlServer, suffix } from './support.js';

describe.skipIf(!isSqlServer())('SQL Server 主库', () => {
  let resources: { dataSource: DataSource; redis: RedisClient };
  let db: DataSource;

  beforeAll(async () => {
    resources = await connect();
    db = resources.dataSource;
  });

  afterAll(async () => {
    await disconnect(resources);
  });

  const job = (name: string): Record<string, unknown> => ({
    name,
    status: 1,
    handler_name: name,
    cron_expression: '0 0 0 1 1 ?',
    retry_count: 0,
    retry_interval: 0,
    monitor_timeout: 0,
    ...insertAudit('2026-01-02 03:04:05.678', null),
  });

  it('datetime2、date 按墙上时间读成文本，bigint 不丢精度，bit 为布尔，NULL 仍为 null', async () => {
    const [row] = (await db.query(
      "SELECT CAST('2026-01-02 03:04:05.678' AS DATETIME2) AS dt, CAST('2026-01-02' AS DATE) AS d, CAST('03:04:05' AS TIME) AS t, " +
        'CAST(9007199254740993 AS BIGINT) AS big, CAST(1 AS BIT) AS yes, CAST(NULL AS DATETIME2) AS none',
    )) as Array<Record<string, unknown>>;
    expect(row).toEqual({ dt: '2026-01-02 03:04:05.678', d: '2026-01-02', t: '03:04:05', big: '9007199254740993', yes: true, none: null });
  });

  it('启动检查按当前 schema 找表与列', async () => {
    expect(await findMissingSchema(db, { system_users: ['id', 'username'], infra_job: ['id', 'nope'], no_such_table: ['id'] })).toEqual([
      'infra_job.nope',
      'no_such_table',
    ]);
  });

  it('插入返回自增主键；带显式主键时数据库拒绝，不写入', async () => {
    const name = `it-${suffix()}`;
    const id = await insertRow(db.manager, 'infra_job', job(name));
    const rows = (await db.query('SELECT id, create_time FROM infra_job WHERE name = @0', [name])) as unknown[];
    expect(rows).toEqual([{ id: id.toString(), create_time: '2026-01-02 03:04:05.678' }]);
    await expect(insertRow(db.manager, 'infra_job', { ...job(`${name}-x`), id: id + 1000n })).rejects.toMatchObject({ driverError: { number: 544 } });
    expect(await db.query('SELECT id FROM infra_job WHERE name = @0', [`${name}-x`])).toEqual([]);
  });

  it('清理按批删除，只删早于截止时间的行', async () => {
    const table = `it_clean_${suffix()}`;
    await db.query(`CREATE TABLE ${table} (id BIGINT IDENTITY PRIMARY KEY, create_time DATETIME2 NOT NULL)`);
    try {
      await db.query(`INSERT INTO ${table} (create_time) VALUES ('2000-01-01'), ('2000-01-02'), ('2000-01-03'), ('2099-01-01')`);
      expect(await cleanBefore(db.manager, clock, table, 'create_time', 14, 2)).toBe(3);
      expect(await db.query(`SELECT create_time FROM ${table}`)).toEqual([{ create_time: '2099-01-01 00:00:00.000' }]);
    } finally {
      await db.query(`DROP TABLE ${table}`);
    }
  });

  it('多选条件按成员的类型与值匹配，NULL 列取反也不命中', async () => {
    const table = `it_json_${suffix()}`;
    await db.query(`CREATE TABLE ${table} (id BIGINT PRIMARY KEY, v NVARCHAR(100) NULL)`);
    try {
      await db.query(`INSERT INTO ${table} (id, v) VALUES (1, '[1,2]'), (2, '["1"]'), (3, '[11]'), (4, NULL), (5, '[true]')`);
      const ids = async (value: bigint | string | boolean, negate: boolean): Promise<string[]> => {
        const query = db.createQueryBuilder().select('t.id', 'id').from(table, 't');
        const rows = await jsonContainsIfPresent(query, 't.v', value, negate).orderBy('t.id').getRawMany<{ id: string }>();
        return rows.map((row) => row.id);
      };
      expect(await ids(1n, false)).toEqual(['1']);
      expect(await ids('1', false)).toEqual(['2']);
      expect(await ids(true, false)).toEqual(['5']);
      expect(await ids(1n, true)).toEqual(['2', '3', '5']);
    } finally {
      await db.query(`DROP TABLE ${table}`);
    }
  });

  it('共享锁与排他锁互斥，不挡普通读', async () => {
    const holder = db.createQueryRunner();
    await holder.startTransaction();
    try {
      const query = holder.manager.createQueryBuilder().select('c.id', 'id').from('infra_config', 'c').orderBy('c.id').limit(1);
      const row = await lockRows(query, 'share').getRawOne<{ id: string }>();
      await expect(db.query('SELECT id FROM infra_config WITH (UPDLOCK, ROWLOCK, NOWAIT) WHERE id = @0', [row!.id])).rejects.toMatchObject({
        driverError: { number: 1222 },
      });
      expect(await db.query('SELECT id FROM infra_config WITH (NOWAIT) WHERE id = @0', [row!.id])).toEqual([{ id: row!.id }]);
    } finally {
      await holder.rollbackTransaction();
      await holder.release();
    }
  });

  it('主库与 jdbc:sqlserver:// 外部数据源读出相同的表结构；密码不对时连接校验失败', async () => {
    const url = new URL(process.env.YUDAO_TEST_DATABASE_URL ?? '');
    const jdbc = `jdbc:sqlserver://${url.host};databaseName=${url.pathname.slice(1)};encrypt=true;trustServerCertificate=true`;
    const password = decodeURIComponent(url.password);
    const master = await new MetaReader((sql, params) => db.query(sql, [...params]), 'sqlserver').getTable('system_users');
    const connection = await openJdbc(jdbc, url.username, password);
    try {
      expect(await new MetaReader((sql, params) => connection.query(sql, params), connection.dialect).getTable('system_users')).toEqual(master);
    } finally {
      await connection.close();
    }
    expect(master).toMatchObject({ name: 'system_users', havePrimaryKey: true });
    expect(master?.comment).not.toBe('');
    const field = (name: string) => master?.fields.find((item) => item.name === name);
    expect(field('id')).toMatchObject({ jdbcType: 'BIGINT', javaType: 'Long', keyFlag: true, nullable: false });
    expect(field('status')).toMatchObject({ jdbcType: 'SMALLINT', javaType: 'Integer', keyFlag: false });
    expect(field('login_date')).toMatchObject({ jdbcType: 'TIMESTAMP', javaType: 'LocalDateTime', nullable: true });
    expect(field('deleted')).toMatchObject({ jdbcType: 'BIT', javaType: 'Boolean' });
    expect(await isConnectionOk(jdbc, url.username, `${password}x`)).toBe(false);
  });

  describe('短信签发锁', () => {
    const repository = new SmsRepository();
    const randomMobile = (): string => `139${String(randomInt(0, 100_000_000)).padStart(8, '0')}`;
    const spid = async (manager: EntityManager): Promise<number> => ((await manager.query('SELECT @@SPID AS id')) as Array<{ id: number }>)[0]!.id;
    const alive = async (id: number): Promise<boolean> =>
      ((await db.query('SELECT session_id FROM sys.dm_exec_sessions WHERE session_id = @0', [id])) as unknown[]).length > 0;
    const written = (mobile: string): Promise<unknown[]> => db.query('SELECT id FROM system_sms_code WHERE mobile = @0', [mobile]) as Promise<unknown[]>;

    async function eventually(check: () => Promise<boolean>): Promise<void> {
      const deadline = Date.now() + 10_000;
      while (!(await check())) {
        expect(Date.now()).toBeLessThan(deadline);
        await new Promise((resolve) => setTimeout(resolve, 50));
      }
    }

    function service(sent: string[], target = repository): SmsCodeService {
      const sms = {
        sendSingleSms: async (_operator: unknown, mobile: string) => {
          sent.push(mobile);
          return 1n;
        },
      };
      return new SmsCodeService(db, target, sms as unknown as SmsService, resources.redis, clock, defaultSmsCodeConfig());
    }

    it('同一手机号互斥，不同库互不影响；提交、废弃后放开', async () => {
      const peer = await connectPeerDatabase();
      const mobile = randomMobile();
      try {
        const holder = await DbSession.open(db);
        const local = await DbSession.open(db);
        const other = await DbSession.open(peer);
        expect(await repository.tryLockMobile(holder.manager, mobile)).toBe(true);
        expect(await repository.tryLockMobile(local.manager, mobile)).toBe(false);
        expect(await repository.tryLockMobile(other.manager, mobile)).toBe(true);
        await holder.commit();
        await holder.release();
        expect(await repository.tryLockMobile(local.manager, mobile)).toBe(true);
        const id = await spid(local.manager);
        await local.discard();
        await other.release();
        await eventually(async () => !(await alive(id)));
        const next = await DbSession.open(db);
        expect(await repository.tryLockMobile(next.manager, mobile)).toBe(true);
        await next.release();
      } finally {
        await peer.destroy();
      }
    });

    it('语句超时后废弃会话：连接池上限为 1 时名额归还，之后的语句用新连接', { timeout: 60_000 }, async () => {
      const single = await createDataSource({ url: process.env.YUDAO_TEST_DATABASE_URL ?? '', poolSize: 1 });
      try {
        let last = 0;
        for (let i = 0; i < 3; i++) {
          const session = await DbSession.open(single);
          const id = await spid(session.manager);
          expect(id).toBeGreaterThan(0);
          const started = Date.now();
          await expect(session.within(200, (manager) => manager.query("WAITFOR DELAY '00:00:20'"))).rejects.toBeInstanceOf(DbSessionTimeoutError);
          expect(Date.now() - started).toBeLessThan(5_000);
          await eventually(async () => !(await alive(id)));
          last = id;
        }
        expect(last).toBeGreaterThan(0);
        expect(await single.query('SELECT 1 AS one')).toEqual([{ one: 1 }]);
      } finally {
        await single.destroy();
      }
    });

    it('签发在提交后发送；Redis 租期失效时后来者仍被数据库锁挡住，只签发一条', { timeout: 60_000 }, async () => {
      const mobile = randomMobile();
      const sent: string[] = [];
      const codes = service(sent);
      const send = (): Promise<void> => codes.sendSmsCode(TenantScope.of(1n), null, mobile, 1, `10.1.${randomInt(0, 256)}.${randomInt(1, 255)}`);
      const blocker = db.createQueryRunner();
      try {
        await blocker.startTransaction();
        await blocker.query('SELECT TOP 1 id FROM system_sms_code WITH (TABLOCKX, HOLDLOCK)');
        const first = send();
        first.catch(() => undefined);
        // 第一次签发取到应用锁后停在读验证码表。APPLOCK_TEST 只查询，不会抢在它前面取到锁
        await eventually(async () => {
          const [lock] = (await db.query("SELECT APPLOCK_TEST('public', @0, 'Exclusive', 'Session') AS free", [
            `yudao:sms_code_send:${mobile}`,
          ])) as Array<{ free: number }>;
          return lock?.free === 0;
        });
        await resources.redis.del(`sms_code_send_lock:${mobile}`);
        const error = await send().catch((caught: unknown) => caught);
        expect(error).toBeInstanceOf(ServiceException);
        expect((error as ServiceException).code).toBe(ErrorCodes.SMS_CODE_SEND_TOO_FAST.code);
        await blocker.rollbackTransaction();
        await first;
        expect(await written(mobile)).toHaveLength(1);
        expect(sent).toEqual([mobile]);
      } finally {
        if (blocker.isTransactionActive) {
          await blocker.rollbackTransaction();
        }
        await blocker.release();
        await db.query('DELETE FROM system_sms_code WHERE mobile = @0', [mobile]);
      }
    });

    it('写入后、提交前会话被断开：没有写入，也不发送', { timeout: 60_000 }, async () => {
      const mobile = randomMobile();
      const sent: string[] = [];
      class KilledBeforeCommit extends SmsRepository {
        override async insertCode(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
          const id = await super.insertCode(manager, values);
          await db.query(`KILL ${await spid(manager)}`);
          return id;
        }
      }
      await expect(service(sent, new KilledBeforeCommit()).sendSmsCode(TenantScope.of(1n), null, mobile, 1, '10.2.0.1')).rejects.toThrow();
      expect(sent).toEqual([]);
      expect(await written(mobile)).toEqual([]);
      await service(sent).sendSmsCode(TenantScope.of(1n), null, mobile, 1, '10.2.0.1');
      expect(sent).toEqual([mobile]);
      await db.query('DELETE FROM system_sms_code WHERE mobile = @0', [mobile]);
    });
  });
});
