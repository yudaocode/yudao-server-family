import { describe, expect, it } from 'vitest';
import type { DataSource } from 'typeorm';

import { SystemError } from '../exception/service-exception.js';
import { DbSession } from './session.js';

/** QueryRunner 替身：记录 connect、release 与物理连接的 destroy 顺序。 */
function dataSource(options: { connectError?: Error; connection?: unknown; destroyError?: Error } = {}) {
  const events: string[] = [];
  const connection = options.connection ?? {
    destroy: () => {
      events.push('destroy');
      if (options.destroyError !== undefined) {
        throw options.destroyError;
      }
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
  return { source: { createQueryRunner: () => runner } as unknown as DataSource, events, runner };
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

  it('discard 先关闭物理连接（移出连接池）再交还 QueryRunner', async () => {
    const { source, events } = dataSource();
    const session = await DbSession.open(source);
    await session.discard();
    await session.release();
    expect(events).toEqual(['connect', 'destroy', 'release']);
  });

  it('关闭物理连接出错时仍交还 QueryRunner，并抛出该错误', async () => {
    const { source, events } = dataSource({ destroyError: new Error('socket already closed') });
    const session = await DbSession.open(source);
    await expect(session.discard()).rejects.toThrow('socket already closed');
    expect(events).toEqual(['connect', 'destroy', 'release']);
  });
});
