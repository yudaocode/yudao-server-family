/**
 * TypeORM 只当查询构造用（nodejs/AGENTS.md 第 6 节）：不注册实体、不 synchronize、不用订阅器改写查询。
 *
 * MySQL 连接上实测过的三处映射（test/integration/db-mapping.it.ts）：
 *   - bigint：mysql2 以 `supportBigNumbers` + `bigNumberStrings` 读成字符串，repository 用 `toBigInt` 转成 bigint；
 *   - bit(1)：读成 Buffer，用 `bitToBoolean` 判断；写入用 `true`/`false`（mysql2 转成 1/0，MySQL 存入 b'1'/b'0'）；
 *   - datetime：以 `dateStrings` 读出原文，经 ZoneClock 按配置的时区换算，写入同样先格式化成该时区的本地时间文本。
 *
 * PostgreSQL（`postgres://`、`postgresql://`，驱动 pg）上对应的映射（同 Go 第 6 节）：
 *   - int8：pg 默认读成字符串；int2、int4 读成 number；numeric 读成字符串；
 *   - `bit(1)` 列在 PostgreSQL 脚本里是 bool（`deleted` 是 int2）：读成 boolean，写入 `true`/`false`；
 *   - timestamp（不带时区）与 date：本连接池把类型解析器换成原文（不经 pg 默认按进程时区转成 Date），同 MySQL 的
 *     `dateStrings`，再经 ZoneClock 换算；写入同样是服务端时区的本地时间文本。
 *
 * SQL Server（`sqlserver://`，驱动 mssql）：bigint 读成字符串，bit 读成 boolean；datetime2、date 由 {@link sqlServerDriver} 换回
 * 墙上时间的文本，其余同上。
 */
import pg from 'pg';
import { DataSource, type EntityManager } from 'typeorm';
import { DbType } from './enums/db-type.js';

export interface DatabaseOptions {
  /** mysql:// 或 mariadb://用户:密码@主机:端口/库名，或 postgres://（postgresql://）用户:密码@主机:端口/库名[?sslmode=…]，
   * 或 sqlserver://用户:密码@主机:端口/库名[?encrypt=…&trustServerCertificate=…] */
  url: string;
  /** 连接池上限。 */
  poolSize: number;
}

/** PostgreSQL 的类型编号：timestamp、date 原样读出文本。 */
const PG_TEXT_TYPES = new Set([1114, 1082]);

/** 本连接池的类型解析器：timestamp、date 为原文，其余用 pg 默认。不改 pg 的全局解析器。 */
const PG_TYPES = {
  getTypeParser(oid: number, format?: 'text' | 'binary'): (value: string) => unknown {
    if (PG_TEXT_TYPES.has(oid) && format !== 'binary') {
      return (value: string) => value;
    }
    return (format === 'binary' ? pg.types.getTypeParser(oid, 'binary') : pg.types.getTypeParser(oid, 'text')) as (
      value: string,
    ) => unknown;
  },
};

/**
 * 主库地址的 `sslmode`（libpq 写法）：缺省与 disable 为明文；require 加密但不校验证书；verify-ca、verify-full 都校验证书链
 * 与主机名。主库的 verify-ca 比 libpq 严格是本仓库规范选定的语义（nodejs/AGENTS.md 第 11 节，与 MySQL 外置数据源把 VERIFY_CA
 * 当作 VERIFY_IDENTITY 一致），不是 Node 做不到只验证书链：外置 `jdbc:postgresql://` 数据源的 verify-ca 就用
 * `checkServerIdentity` 跳过主机名（infra/datasource/jdbc.ts pgSslAttempts，与 pgjdbc 一致）。主库不放宽。两个入口在测试证书上的
 * 实测边界见 nodejs/AGENTS.md 第 11 节「sslmode 实测」。其它参数或取值拒绝启动，不静默忽略。
 */
function pgSsl(url: URL): false | { rejectUnauthorized: boolean } {
  for (const key of url.searchParams.keys()) {
    if (key !== 'sslmode') {
      throw new Error(`PostgreSQL 地址不支持的参数 ${key}（只支持 sslmode）`);
    }
  }
  const mode = url.searchParams.get('sslmode');
  switch (mode) {
    case null:
    case 'disable':
      return false;
    case 'require':
      return { rejectUnauthorized: false };
    case 'verify-ca':
    case 'verify-full':
      return { rejectUnauthorized: true };
    default:
      throw new Error(`PostgreSQL 地址不支持的 sslmode=${mode}（只支持 disable、require、verify-ca、verify-full）`);
  }
}

/** 主库地址的 `encrypt`（默认 true）与 `trustServerCertificate`（默认 false），含义同 mssql-jdbc；其它参数或取值拒绝启动。 */
function sqlServerTls(url: URL): { encrypt: boolean; trustServerCertificate: boolean } {
  const tls = { encrypt: true, trustServerCertificate: false };
  for (const [key, value] of url.searchParams) {
    if (key !== 'encrypt' && key !== 'trustServerCertificate') {
      throw new Error(`SQL Server 地址不支持的参数 ${key}（只支持 encrypt、trustServerCertificate）`);
    }
    if (value !== 'true' && value !== 'false') {
      throw new Error(`SQL Server 地址不支持的 ${key}=${value}（只支持 true、false）`);
    }
    tls[key] = value === 'true';
  }
  return tls;
}

/**
 * mssql 驱动，日期时间类型换成文本：连接开了 useUTC，tedious 把库里的墙上时间当作 UTC 构造 Date，这里原样取回，不经时区换算。
 */
async function sqlServerDriver(): Promise<unknown> {
  const { default: mssql } = await import('mssql');
  const text = (start: number, end: number) => (value: Date | null) => value?.toISOString().replace('T', ' ').slice(start, end) ?? null;
  for (const type of [mssql.TYPES.DateTime2, mssql.TYPES.DateTime, mssql.TYPES.SmallDateTime]) {
    mssql.valueHandler.set(type, text(0, 23));
  }
  mssql.valueHandler.set(mssql.TYPES.Date, text(0, 10));
  mssql.valueHandler.set(mssql.TYPES.Time, text(11, 19));
  return mssql;
}

/** 创建并连接数据源；URL 支持 mysql://、mariadb://、postgres://（postgresql://）与 sqlserver://。 */
export async function createDataSource(options: DatabaseOptions): Promise<DataSource> {
  const url = new URL(options.url);
  const common = {
    host: url.hostname,
    username: decodeURIComponent(url.username),
    password: decodeURIComponent(url.password),
    database: decodeURIComponent(url.pathname.replace(/^\//, '')),
    synchronize: false,
    migrationsRun: false,
    entities: [],
    subscribers: [],
    logging: false,
  };
  const { poolSize } = options;
  let dataSource: DataSource;
  if (url.protocol === 'mysql:' || url.protocol === 'mariadb:') {
    dataSource = new DataSource({
      ...common,
      poolSize,
      type: url.protocol === 'mariadb:' ? DbType.MARIA_DB : DbType.MY_SQL,
      port: url.port === '' ? 3306 : Number(url.port),
      charset: 'utf8mb4_unicode_ci',
      supportBigNumbers: true,
      bigNumberStrings: true,
      dateStrings: true,
    });
  } else if (url.protocol === 'postgres:' || url.protocol === 'postgresql:') {
    dataSource = new DataSource({
      ...common,
      poolSize,
      type: DbType.POSTGRE_SQL,
      port: url.port === '' ? 5432 : Number(url.port),
      ssl: pgSsl(url),
      extra: { types: PG_TYPES },
    });
  } else if (url.protocol === 'sqlserver:') {
    dataSource = new DataSource({
      ...common,
      type: DbType.SQL_SERVER,
      port: url.port === '' ? 1433 : Number(url.port),
      driver: await sqlServerDriver(),
      // 语句不限时，同其它数据库（mssql 默认 15 秒）
      requestTimeout: 0,
      pool: { max: poolSize },
      options: { ...sqlServerTls(url), useUTC: true },
    });
  } else {
    throw new Error(`暂不支持的数据库协议 ${url.protocol}（只支持 mysql://、mariadb://、postgres://、postgresql://、sqlserver://）`);
  }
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
