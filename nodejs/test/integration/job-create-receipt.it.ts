/**
 * 定时任务创建在写库结果不确定时的恢复（job.service.ts insertedRow）。真实的 JobService、JobRepository 与 insertRow，连本轮
 * MySQL 或 PostgreSQL；在真实事务边界注入可控故障：
 *
 * - 回执缺失：真实提交后向服务抛出受控错误（模拟 COMMIT 响应丢失）；
 * - 回滚：在事务里插入之后抛错，数据库实际回滚。
 *
 * 断言库里的行、恢复时重读到的行与调度登记（scheduleFirst）的主键：PostgreSQL 上请求里的 id 被序列值覆盖，恢复必须按
 * insertRow 实际取到的主键重读（修订前按请求 id 重读，已提交的任务查不到、不调度）；不重复写入，不读回别人已占用该 id 的行。
 * 没有中断真实网络，也没有经 HTTP。
 */
import { randomInt } from 'node:crypto';

import type { DataSource, EntityManager } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';

import type { InsertKey } from '../../src/framework/db/columns.js';
import { ZoneOffsets } from '../../src/framework/job/calendar.js';
import type { JobScheduler } from '../../src/framework/job/scheduler.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';
import { JobStatus } from '../../src/infra/enums/index.js';
import type { Job } from '../../src/infra/job/job.repository.js';
import { JobRepository } from '../../src/infra/job/job.repository.js';
import { JobService } from '../../src/infra/job/job.service.js';
import { clock, connect, dialectSql, disconnect, isPostgres, isSqlServer, suffix } from './support.js';

let resources: { dataSource: DataSource; redis: RedisClient };

beforeAll(async () => {
  resources = await connect();
});

afterAll(async () => {
  await disconnect(resources);
});

type Mode = 'normal' | 'no-receipt' | 'rollback';

interface Outcome {
  /** insertRow 在发出 INSERT 前确定的主键（PostgreSQL 的序列值，MySQL 的显式编号）。 */
  allocated: bigint | null;
  /** 本处理器名在库里的任务编号。 */
  rows: string[];
  /** 恢复时 selectList 重读到的编号。 */
  lookups: string[][];
  /** scheduleFirst 登记的编号。 */
  scheduled: string[];
  error: unknown;
  returned: bigint | null;
}

async function createWith(mode: Mode, handler: string, requestId: bigint | null): Promise<Outcome> {
  const { dataSource } = resources;
  const repository = new JobRepository();
  const scheduled: string[] = [];
  const scheduler = {
    hasHandler: () => true,
    zoneOffsets: () => ZoneOffsets.of('Asia/Shanghai'),
    scheduleFirst: vi.fn((definition: { id: bigint }) => {
      scheduled.push(definition.id.toString());
      return true;
    }),
    schedule: vi.fn(() => true),
    remove: vi.fn(),
    unschedule: vi.fn(),
    trigger: vi.fn(),
    knownIds: () => [],
  } as unknown as JobScheduler;
  const service = new JobService(dataSource, repository, clock, scheduler);
  const insert = repository.insert.bind(repository);
  let allocated: bigint | null = null;
  // 只记写库之后的重读；写库之前的处理器名查重（取第一行）不算
  let inserting = false;
  vi.spyOn(repository, 'insert').mockImplementation(
    async (manager: EntityManager, values: Record<string, unknown>, key?: InsertKey) => {
      inserting = true;
      const id = await insert(manager, values, key);
      allocated = key?.id ?? null;
      if (mode === 'rollback') {
        throw new Error('受控故障：插入后回滚');
      }
      if (mode === 'no-receipt') {
        // createJob 在外层事务里登记任务。嵌套 transaction 只释放保存点，随后抛错会回滚外层事务。
        const runner = manager.queryRunner!;
        const commit = runner.commitTransaction.bind(runner);
        vi.spyOn(runner, 'commitTransaction').mockImplementationOnce(async () => {
          await commit();
          throw new Error('受控故障：已提交但回执缺失');
        });
      }
      return id;
    },
  );
  const read = repository.selectList.bind(repository);
  const lookups: string[][] = [];
  vi.spyOn(repository, 'selectList').mockImplementation(async (...args: Parameters<JobRepository['selectList']>) => {
    const result: Job[] = await read(...args);
    if (inserting) {
      lookups.push(result.map((job) => job.id.toString()));
    }
    return result;
  });
  let error: unknown = null;
  let returned: bigint | null = null;
  try {
    returned = await service.createJob(1n, {
      id: requestId,
      name: handler,
      handlerName: handler,
      handlerParam: 'receipt-probe',
      cronExpression: '0 0 1 * * ?',
      retryCount: 0,
      retryInterval: 0,
      monitorTimeout: 0,
    } as never);
  } catch (caught) {
    error = caught;
  }
  const rows = (await dataSource.query(
    dialectSql(`SELECT CAST(id AS ${isPostgres() || isSqlServer() ? 'VARCHAR(20)' : 'CHAR'}) AS id FROM infra_job WHERE handler_name = ? ORDER BY id`),
    [handler],
  )) as Array<{ id: string }>;
  return { allocated, rows: rows.map((row) => row.id), lookups, scheduled, error, returned };
}

/** 本轮不会被序列或自增取到的显式编号。 */
function farId(): bigint {
  return 8_800_000_000n + BigInt(randomInt(0, 100_000_000));
}

describe('定时任务创建：写库结果不确定时按实际主键恢复', () => {
  // SQL Server 的自增列不接受显式主键（sqlserver.it.ts），带 id 的几条只在其它数据库上跑
  const explicit = it.skipIf(isSqlServer());

  explicit('正常创建：返回并调度实际主键（PostgreSQL 上不是请求里的 id）', async () => {
    const handler = `itReceiptNormal${suffix()}`;
    const requestId = farId();
    const outcome = await createWith('normal', handler, requestId);
    expect(outcome.error).toBeNull();
    expect(outcome.rows).toHaveLength(1);
    expect(outcome.returned?.toString()).toBe(outcome.rows[0]);
    expect(outcome.scheduled).toEqual(outcome.rows);
    expect(outcome.rows[0] === requestId.toString()).toBe(!isPostgres());
  });

  explicit('显式 id、已提交但回执缺失：按实际主键重读并调度一次，不重复写入', async () => {
    const handler = `itReceiptLost${suffix()}`;
    const requestId = farId();
    const outcome = await createWith('no-receipt', handler, requestId);
    expect(String(outcome.error)).toContain('回执缺失');
    expect(outcome.rows).toHaveLength(1);
    expect(outcome.allocated?.toString()).toBe(outcome.rows[0]);
    expect(outcome.rows[0] === requestId.toString()).toBe(!isPostgres());
    expect(outcome.lookups).toEqual([outcome.rows]);
    expect(outcome.scheduled).toEqual(outcome.rows);
  });

  explicit('显式 id、插入后真正回滚：重读为空，不调度', async () => {
    const handler = `itReceiptRollback${suffix()}`;
    const outcome = await createWith('rollback', handler, farId());
    expect(String(outcome.error)).toContain('回滚');
    expect(outcome.allocated).not.toBeNull();
    expect(outcome.rows).toEqual([]);
    expect(outcome.lookups).toEqual([[]]);
    expect(outcome.scheduled).toEqual([]);
  });

  it('不带 id、回执缺失：按写入的列重读到本次的行', async () => {
    const handler = `itReceiptAuto${suffix()}`;
    const outcome = await createWith('no-receipt', handler, null);
    expect(outcome.rows).toHaveLength(1);
    expect(outcome.allocated === null).toBe(!isPostgres());
    expect(outcome.lookups).toEqual([outcome.rows]);
    expect(outcome.scheduled).toEqual(outcome.rows);
  });

  explicit('请求 id 已被别的任务占用：不读回、不调度那一行', async () => {
    const { dataSource } = resources;
    const other = `itReceiptOther${suffix()}`;
    const handler = `itReceiptClash${suffix()}`;
    const requestId = farId();
    await dataSource.query(
      dialectSql(
        'INSERT INTO infra_job (id, name, status, handler_name, handler_param, cron_expression, retry_count, retry_interval, ' +
          "monitor_timeout, creator, create_time, updater, update_time, deleted) VALUES (?, ?, 1, ?, 'receipt-probe', ?, " +
          "0, 0, 0, '1', ?, '1', ?, b'0')",
      ),
      // CRON 里的问号走参数：dialectSql 把 SQL 里的每个 ? 都换成占位符
      [requestId.toString(), other, other, '0 0 1 * * ?', clock.format(new Date()), clock.format(new Date())],
    );
    const outcome = await createWith('no-receipt', handler, requestId);
    expect(outcome.scheduled).not.toContain(requestId.toString());
    for (const ids of outcome.lookups) {
      expect(ids).not.toContain(requestId.toString());
    }
    const others = (await dataSource.query(dialectSql('SELECT handler_name AS h FROM infra_job WHERE id = ?'), [
      requestId.toString(),
    ])) as Array<{ h: string }>;
    expect(others.map((row) => row.h)).toEqual([other]);
    if (isPostgres()) {
      // 序列取到新主键，本次的行照常写入并按它恢复
      expect(outcome.rows).toHaveLength(1);
      expect(outcome.rows[0]).not.toBe(requestId.toString());
      expect(outcome.scheduled).toEqual(outcome.rows);
    } else {
      // MySQL 照写显式 id，主键冲突是 MySQL 自己的错误（确定未写入），不重读
      expect(outcome.rows).toEqual([]);
      expect(outcome.lookups).toEqual([]);
      expect(outcome.scheduled).toEqual([]);
    }
  });
});

it.skipIf(!isPostgres())('PostgreSQL CHECK 拒绝暂停时保留当前调度，不按旧记录重复登记', async () => {
  const { dataSource } = resources;
  const handler = `itReceiptCheck${suffix()}`;
  const created = await createWith('normal', handler, null);
  expect(created.error).toBeNull();
  const id = created.returned!;
  const repository = new JobRepository();
  const scheduler = { hasHandler: () => true, schedule: vi.fn(), unschedule: vi.fn(), pause: vi.fn() };
  const service = new JobService(dataSource, repository, clock, scheduler as unknown as JobScheduler);
  const constraint = `it_stop_${id}`;
  await dataSource.query(
    `ALTER TABLE infra_job ADD CONSTRAINT ${constraint} CHECK (id <> ${id} OR status <> ${JobStatus.STOP})`,
  );
  try {
    await expect(service.updateJobStatus(1n, id, JobStatus.STOP)).rejects.toMatchObject({
      driverError: { code: '23514', severity: 'ERROR', constraint },
    });
    expect(await dataSource.query('SELECT status FROM infra_job WHERE id = $1', [id.toString()])).toEqual([
      { status: JobStatus.NORMAL },
    ]);
    expect(scheduler.schedule).not.toHaveBeenCalled();
    expect(scheduler.unschedule).not.toHaveBeenCalled();
    expect(scheduler.pause).not.toHaveBeenCalled();
  } finally {
    await dataSource.query(`ALTER TABLE infra_job DROP CONSTRAINT ${constraint}`);
  }
});
