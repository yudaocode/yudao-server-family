/**
 * 独占连接池里一条物理连接的数据库会话，给 MySQL 的会话级状态用（如 GET_LOCK 命名锁）：manager 上的语句都在这条连接上执行。
 *
 * 归还前要确认会话状态已经清理干净。TypeORM 1.1.4 的 MysqlQueryRunner#release 只调用 mysql2 PoolConnection#release，
 * 连接原样回到池里，下一个借用者接着用同一个服务端会话（数据源没有开 mysql2 的 resetOnRelease，归还时不发 COM_RESET_CONNECTION）；
 * mysql2 3.26 只在连接级错误（连接的 error、end 事件）时把连接移出池，语句报错不移出。清理结果不确定时用 discard：
 * PoolConnection#destroy 把连接移出池并关闭 socket，服务端随会话结束收回命名锁；之后 QueryRunner#release 对它不再归还。
 */
import type { DataSource, EntityManager, QueryRunner } from 'typeorm';

import { SystemError } from '../exception/service-exception.js';

/** mysql2 PoolConnection 里用到的部分。 */
interface PhysicalConnection {
  destroy(): void;
}

function isPhysicalConnection(value: unknown): value is PhysicalConnection {
  return typeof (value as { destroy?: unknown } | null)?.destroy === 'function';
}

export class DbSession {
  private closed = false;

  private constructor(
    private readonly runner: QueryRunner,
    private readonly connection: PhysicalConnection,
  ) {}

  /** 从连接池取一条连接；取不到时抛出原错误，这时没有占用连接。 */
  static async open(dataSource: DataSource): Promise<DbSession> {
    const runner = dataSource.createQueryRunner();
    let connection: unknown;
    try {
      connection = await runner.connect();
    } catch (error) {
      await runner.release();
      throw error;
    }
    if (!isPhysicalConnection(connection)) {
      await runner.release();
      throw new SystemError('数据库驱动的连接不能废弃，不能用作独占会话');
    }
    return new DbSession(runner, connection);
  }

  get manager(): EntityManager {
    return this.runner.manager;
  }

  /** 会话状态已确认清理：连接归还连接池。 */
  async release(): Promise<void> {
    if (this.markClosed()) {
      await this.runner.release();
    }
  }

  /** 会话状态不确定：关闭物理连接，不归还连接池。 */
  async discard(): Promise<void> {
    if (this.markClosed()) {
      try {
        this.connection.destroy();
      } finally {
        await this.runner.release();
      }
    }
  }

  private markClosed(): boolean {
    if (this.closed) {
      return false;
    }
    this.closed = true;
    return true;
  }
}
