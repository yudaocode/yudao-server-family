/**
 * TypeORM 只当查询构造用（nodejs/AGENTS.md 第 6 节）：不注册实体、不 synchronize、不用订阅器改写查询。
 *
 * MySQL 连接上实测过的三处映射（test/integration/db-mapping.it.ts）：
 *   - bigint：mysql2 以 `supportBigNumbers` + `bigNumberStrings` 读成字符串，repository 用 `toBigInt` 转成 bigint；
 *   - bit(1)：读成 Buffer，用 `bitToBoolean` 判断；写入用 `true`/`false`（mysql2 转成 1/0，MySQL 存入 b'1'/b'0'）；
 *   - datetime：以 `dateStrings` 读出原文，经 ZoneClock 按配置的时区换算，写入同样先格式化成该时区的本地时间文本。
 */
import { DataSource, type EntityManager } from 'typeorm';

export interface DatabaseOptions {
  /** mysql://用户:密码@主机:端口/库名 */
  url: string;
  /** 连接池上限。 */
  poolSize: number;
}

/** 创建并连接数据源；URL 只支持 mysql。PostgreSQL 在实跑通过之前不开放。 */
export async function createDataSource(options: DatabaseOptions): Promise<DataSource> {
  const url = new URL(options.url);
  if (url.protocol !== 'mysql:') {
    throw new Error(`暂不支持的数据库协议 ${url.protocol}（当前只支持 mysql://）`);
  }
  const dataSource = new DataSource({
    type: 'mysql',
    host: url.hostname,
    port: url.port === '' ? 3306 : Number(url.port),
    username: decodeURIComponent(url.username),
    password: decodeURIComponent(url.password),
    database: decodeURIComponent(url.pathname.replace(/^\//, '')),
    charset: 'utf8mb4_unicode_ci',
    supportBigNumbers: true,
    bigNumberStrings: true,
    dateStrings: true,
    synchronize: false,
    migrationsRun: false,
    entities: [],
    subscribers: [],
    logging: false,
    poolSize: options.poolSize,
  });
  await dataSource.initialize();
  return dataSource;
}

/** 在一个事务里执行；回调抛错时整体回滚。repository 通过参数接收 EntityManager，不自己开启事务。 */
export function transaction<T>(dataSource: DataSource, work: (manager: EntityManager) => Promise<T>): Promise<T> {
  return dataSource.transaction(work);
}

/** 在 READ COMMITTED 隔离级别的事务里执行（Java @Transactional(isolation = READ_COMMITTED) 的方法）。 */
export function readCommittedTransaction<T>(
  dataSource: DataSource,
  work: (manager: EntityManager) => Promise<T>,
): Promise<T> {
  return dataSource.transaction('READ COMMITTED', work);
}
