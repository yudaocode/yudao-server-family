import { describe, expect, it } from 'vitest';
import type { DataSource } from 'typeorm';

import { SystemError } from '../common/exception/service-exception.js';
import { DbSession, DbSessionTimeoutError } from './session.js';

/** QueryRunner 替身：记录 connect、release 与物理连接的 destroy、socket 关闭的顺序。 */
function dataSource(options: { connectError?: Error; connection?: unknown; destroyError?: Error } = {}) {
  const events: string[] = [];
  const connection = options.connection ?? {
    destroy: () => {
      events.push('destroy');
      if (options.destroyError !== undefined) {
        throw options.destroyError;
      }
    },
    stream: {
      destroy: () => {
        events.push('socket');
      },
    },
  };
  const runner = {
    manager: { runner: true },
    connect: async () => {
      events.push('connect');
      if (options.connectError !== undefined) {
        throw options.connectError;
      }
      return connection;
    },
    release: async () => {
      events.push('release');
    },
  };
  return { source: { options: { type: 'mysql' }, createQueryRunner: () => runner } as unknown as DataSource, events, runner };
}

describe('独占连接的数据库会话', () => {
  it('取不到池连接：交还 QueryRunner 并抛出原错误', async () => {
    const { source, events } = dataSource({ connectError: new Error('Pool is closed.') });
    await expect(DbSession.open(source)).rejects.toThrow('Pool is closed.');
    expect(events).toEqual(['connect', 'release']);
  });

  it('驱动连接不能废弃时拒绝建立会话', async () => {
    const { source, events } = dataSource({ connection: {} });
    await expect(DbSession.open(source)).rejects.toBeInstanceOf(SystemError);
    expect(events).toEqual(['connect', 'release']);
  });

  it('release 归还连接，manager 绑定同一个 QueryRunner，重复关闭不再操作', async () => {
    const { source, events, runner } = dataSource();
    const session = await DbSession.open(source);
    expect(session.manager).toBe(runner.manager);
    await session.release();
    await session.discard();
    expect(events).toEqual(['connect', 'release']);
  });

  it('discard 先关闭物理连接（移出连接池）、立即关闭 socket，再交还 QueryRunner', async () => {
    const { source, events } = dataSource();
    const session = await DbSession.open(source);
    await session.discard();
    await session.release();
    expect(events).toEqual(['connect', 'destroy', 'socket', 'release']);
  });

  it('关闭物理连接出错时仍关闭 socket、交还 QueryRunner，并抛出该错误', async () => {
    const { source, events } = dataSource({ destroyError: new Error('socket already closed') });
    const session = await DbSession.open(source);
    await expect(session.discard()).rejects.toThrow('socket already closed');
    expect(events).toEqual(['connect', 'destroy', 'socket', 'release']);
  });
});

describe('会话上的限时语句（受控替身、小时限）', () => {
  it('时限内完成：返回结果，会话照常可归还', async () => {
    const { source, events, runner } = dataSource();
    const session = await DbSession.open(source);
    expect(await session.within(1_000, async (manager) => ((manager as unknown) === runner.manager ? 1 : 0))).toBe(1);
    await session.release();
    expect(events).toEqual(['connect', 'release']);
  });

  it('时限内报错：原错误抛出，不废弃（由调用方决定）', async () => {
    const { source, events } = dataSource();
    const session = await DbSession.open(source);
    const error = new Error('ER_QUERY_INTERRUPTED');
    await expect(session.within(1_000, () => Promise.reject(error))).rejects.toBe(error);
    expect(events).toEqual(['connect']);
  });

  it('到期无响应：废弃会话（移出连接池、关闭 socket、交还 QueryRunner）并抛出超时；迟到的拒绝不成为未处理的拒绝', async () => {
    const { source, events } = dataSource();
    const session = await DbSession.open(source);
    let rejectLate: (error: Error) => void = () => undefined;
    const pending = new Promise<number>((_resolve, reject) => {
      rejectLate = reject;
    });
    const started = Date.now();
    const error = await session.within(30, () => pending).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(DbSessionTimeoutError);
    expect(error).toBeInstanceOf(SystemError);
    expect((error as Error).message).toBe('数据库会话的语句 30 毫秒内没有完成，已废弃连接');
    expect(Date.now() - started).toBeLessThan(1_000);
    expect(events).toEqual(['connect', 'destroy', 'socket', 'release']);
    // 之后的关闭不再操作
    await session.release();
    await session.discard();
    expect(events).toEqual(['connect', 'destroy', 'socket', 'release']);
    rejectLate(new Error('Connection lost'));
    await new Promise((resolve) => setTimeout(resolve, 20));
  });

  it('到期且废弃本身出错：仍抛超时，废弃的错误作为 cause', async () => {
    const destroyError = new Error('socket already closed');
    const { source, events } = dataSource({ destroyError });
    const session = await DbSession.open(source);
    const error = await session.within(10, () => new Promise<never>(() => undefined)).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(DbSessionTimeoutError);
    expect((error as Error).cause).toBe(destroyError);
    expect(events).toEqual(['connect', 'destroy', 'socket', 'release']);
  });
});

describe('PostgreSQL 的独占会话', () => {
  function pgSource() {
    const events: string[] = [];
    const client = { connection: { stream: { destroy: () => events.push('socket') } } };
    const runner = {
      manager: { runner: true },
      connect: async () => client,
      release: async () => {
        events.push('release');
      },
      releasePostgresConnection: async (err?: Error) => {
        events.push(err === undefined ? 'release' : `release-with-error:${err.message}`);
      },
    };
    return { source: { options: { type: 'postgres' }, createQueryRunner: () => runner } as unknown as DataSource, events };
  }

  it('release 原样归还连接池', async () => {
    const { source, events } = pgSource();
    const session = await DbSession.open(source);
    await session.release();
    await session.discard();
    expect(events).toEqual(['release']);
  });

  it('discard 带错误释放（pg-pool 移出池并关闭连接），再立即关闭 socket；重复关闭不再操作', async () => {
    const { source, events } = pgSource();
    const session = await DbSession.open(source);
    await session.discard();
    await session.release();
    expect(events).toEqual(['release-with-error:废弃独占会话', 'socket']);
  });
});

describe('SQL Server 的独占会话（一个事务）', () => {
  function sqlServerSource() {
    const events: string[] = [];
    const runner = {
      manager: { runner: true },
      isTransactionActive: false,
      databaseConnection: { _acquiredConnection: { close: () => events.push('close') } },
      startTransaction: async () => {
        events.push('begin');
        runner.isTransactionActive = true;
      },
      commitTransaction: async () => {
        events.push('commit');
        runner.isTransactionActive = false;
      },
      rollbackTransaction: async () => {
        events.push('rollback');
        runner.isTransactionActive = false;
        if (events.includes('close')) {
          throw new Error('Connection is closed.');
        }
      },
      release: async () => {
        events.push('release');
      },
    };
    return { source: { options: { type: 'mssql' }, createQueryRunner: () => runner } as unknown as DataSource, events };
  }

  it('提交后归还，不再回滚；没有提交时归还前先回滚', async () => {
    const committed = sqlServerSource();
    const session = await DbSession.open(committed.source);
    expect(session.transactional).toBe(true);
    await session.commit();
    await session.release();
    expect(committed.events).toEqual(['begin', 'commit', 'release']);
    const pending = sqlServerSource();
    await (await DbSession.open(pending.source)).release();
    expect(pending.events).toEqual(['begin', 'rollback', 'release']);
  });

  it('discard 先关闭连接，再结束事务把它交还连接池；已提交时连接可能已被别人借走，不关闭', async () => {
    const active = sqlServerSource();
    await (await DbSession.open(active.source)).discard();
    expect(active.events).toEqual(['begin', 'close', 'rollback', 'release']);
    const committed = sqlServerSource();
    const session = await DbSession.open(committed.source);
    await session.commit();
    await session.discard();
    expect(committed.events).toEqual(['begin', 'commit', 'release']);
  });
});
