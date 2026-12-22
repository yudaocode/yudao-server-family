/**
 * 独占连接池里一条物理连接的数据库会话，给会话级状态用（MySQL 的 GET_LOCK 命名锁、PostgreSQL 的会话级 advisory 锁）：manager 上的
 * 语句都在这条连接上执行。
 *
 * 归还前要确认会话状态已经清理干净。TypeORM 1.1.4 的 MysqlQueryRunner#release 只调用 mysql2 PoolConnection#release，
 * 连接原样回到池里，下一个借用者接着用同一个服务端会话（数据源没有开 mysql2 的 resetOnRelease，归还时不发 COM_RESET_CONNECTION）；
 * mysql2 3.26 只在连接级错误（连接的 error、end 事件）时把连接移出池，语句报错不移出。清理结果不确定时用 discard：
 * PoolConnection#destroy 把连接移出池，服务端随会话结束收回命名锁；之后 QueryRunner#release 对它不再归还。
 *
 * mysql2 3.26.1 的 destroy 只是 close：置 `_closing` 后 `stream.end()` 半关闭，对端不应答时 socket 一直不关；socket 关闭时因为
 * `_closing` 直接返回，进行中的语句不会收到错误，它的 Promise 永不结束。所以 discard 另外 `stream.destroy()` 立即关闭 socket，
 * 限时的语句（within）到期后不再等它。
 *
 * PostgreSQL（pg 8.23 的 Client）用于会话级 advisory 锁：归还时 pg-pool 同样原样放回池里；废弃时带错误释放（pg-pool 移出池并
 * `client.end()`），再 `connection.stream.destroy()` 立即关闭 socket，服务端随会话结束收回 advisory 锁。`client.end()` 只在有
 * 进行中的语句时关闭 socket，空闲时是 Terminate 加半关闭，对端不应答时 socket 不关（test/integration/db-session.it.ts 实测）。
 *
 * SQL Server（mssql）只在事务里固定一条连接，所以会话就是一个事务（{@link DbSession.transactional}）：写入要 {@link DbSession.commit}
 * 才生效，应用锁随事务结束释放。废弃时先关闭 tedious 连接，再结束事务把它交还连接池，连接池取用时剔除已关闭的连接。
 */
import type { DataSource, EntityManager, QueryRunner } from 'typeorm';

import { SystemError } from '../common/exception/service-exception.js';
import { DbType } from './enums/db-type.js';

/** mysql2 PoolConnection 里用到的部分。 */
interface PhysicalConnection {
  destroy(): void;
  /** 底层 socket（net.Socket 或 TLS socket）。 */
  readonly stream?: { destroy(): void } | null;
}

function isPhysicalConnection(value: unknown): value is PhysicalConnection {
  return typeof (value as { destroy?: unknown } | null)?.destroy === 'function';
}

/** pg Client 里用到的部分：`connection.stream` 为底层 socket。 */
interface PgClient {
  readonly connection?: { readonly stream?: { destroy(): void } | null } | null;
}

/** TypeORM PostgresQueryRunner 带错误释放连接（pg-pool 收到错误时移出池并关闭连接）。 */
interface PgQueryRunner {
  releasePostgresConnection(err?: Error): Promise<void>;
}

function isPgQueryRunner(value: unknown): value is PgQueryRunner {
  return typeof (value as { releasePostgresConnection?: unknown } | null)?.releasePostgresConnection === 'function';
}

/** TypeORM SqlServerQueryRunner 事务里的 mssql Transaction，`_acquiredConnection` 是固定的 tedious 连接。 */
interface SqlServerQueryRunner {
  readonly databaseConnection?: { readonly _acquiredConnection?: { close(): void } | null } | null;
}

/** 会话上的限时语句到期：会话已废弃（物理连接已关闭、不回连接池）。 */
export class DbSessionTimeoutError extends SystemError {
  constructor(timeoutMs: number, options?: { cause?: unknown }) {
    super(`数据库会话的语句 ${timeoutMs} 毫秒内没有完成，已废弃连接`, options);
    this.name = 'DbSessionTimeoutError';
  }
}

const EXPIRED: unique symbol = Symbol('expired');

export class DbSession {
  private closed = false;

  private constructor(
    private readonly runner: QueryRunner,
    /** 废弃连接：移出连接池并立即关闭 socket，之后 runner 不再归还它。 */
    private readonly destroy: () => Promise<void>,
    /** 会话是一个事务（SQL Server）；其它数据库逐条自动提交。 */
    readonly transactional = false,
  ) {}

  /** 从连接池取一条连接；取不到时抛出原错误，这时没有占用连接。 */
  static async open(dataSource: DataSource): Promise<DbSession> {
    const runner = dataSource.createQueryRunner();
    const transactional = dataSource.options.type === DbType.SQL_SERVER;
    let connection: unknown;
    try {
      connection = await (transactional ? runner.startTransaction() : runner.connect());
    } catch (error) {
      await runner.release();
      throw error;
    }
    if (transactional) {
      return new DbSession(
        runner,
        async () => {
          if (runner.isTransactionActive) {
            (runner as unknown as SqlServerQueryRunner).databaseConnection?._acquiredConnection?.close();
            // 连接已关闭，回滚必然报错，只为把它交还连接池
            await runner.rollbackTransaction().catch(() => undefined);
          }
          await runner.release();
        },
        true,
      );
    }
    if (dataSource.options.type === DbType.POSTGRE_SQL && isPgQueryRunner(runner)) {
      const client = connection as PgClient;
      return new DbSession(runner, async () => {
        try {
          await runner.releasePostgresConnection(new Error('废弃独占会话'));
        } finally {
          client.connection?.stream?.destroy();
        }
      });
    }
    if (!isPhysicalConnection(connection)) {
      await runner.release();
      throw new SystemError('数据库驱动的连接不能废弃，不能用作独占会话');
    }
    const physical = connection;
    return new DbSession(runner, async () => {
      try {
        try {
          physical.destroy();
        } finally {
          physical.stream?.destroy();
        }
      } finally {
        await runner.release();
      }
    });
  }

  get manager(): EntityManager {
    return this.runner.manager;
  }

  /**
   * 在会话上执行 work，最多等 timeoutMs 毫秒。到期时废弃会话（关闭物理连接、不回连接池），抛出 DbSessionTimeoutError（废弃本身的
   * 错误作为 cause）；work 之后的结果与错误都丢弃（Promise.race 已订阅，迟到的拒绝不成为未处理的拒绝）。这里不取消服务端的语句：
   * 服务端在读到断开时结束会话、收回会话的命名锁，未提交的写入随之回滚。
   */
  async within<T>(timeoutMs: number, work: (manager: EntityManager) => Promise<T>): Promise<T> {
    let timer: NodeJS.Timeout | undefined;
    const expired = new Promise<typeof EXPIRED>((resolve) => {
      timer = setTimeout(() => resolve(EXPIRED), timeoutMs);
    });
    let result: T | typeof EXPIRED;
    try {
      result = await Promise.race([work(this.manager), expired]);
    } finally {
      clearTimeout(timer);
    }
    if (result !== EXPIRED) {
      return result;
    }
    let cause: unknown;
    try {
      await this.discard();
    } catch (error) {
      cause = error;
    }
    throw new DbSessionTimeoutError(timeoutMs, cause === undefined ? undefined : { cause });
  }

  /** 提交会话的事务；会话不是事务时不做事。 */
  async commit(): Promise<void> {
    if (this.runner.isTransactionActive) {
      await this.runner.commitTransaction();
    }
  }

  /** 回滚会话里没有提交的事务；会话不是事务或已提交时不做事。 */
  async rollback(): Promise<void> {
    if (this.runner.isTransactionActive) {
      await this.runner.rollbackTransaction();
    }
  }

  /** 会话状态已确认清理：连接归还连接池。 */
  async release(): Promise<void> {
    if (this.markClosed()) {
      try {
        await this.rollback();
      } finally {
        await this.runner.release();
      }
    }
  }

  /** 会话状态不确定：移出连接池并立即关闭 socket，不归还连接池。 */
  async discard(): Promise<void> {
    if (this.markClosed()) {
      await this.destroy();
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
