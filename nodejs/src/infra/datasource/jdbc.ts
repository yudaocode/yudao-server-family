/**
 * 数据源配置的 JDBC 地址：解析、连接校验（JdbcUtils#isConnectionOK）、打开连接（代码生成读取表结构）与主库展示。按 Go 的
 * 做法解析 Connector/J 与 pgjdbc 的常见写法：`jdbc:mysql://` 用 mysql2，`jdbc:postgresql://` 用 pg，`jdbc:sqlserver://` 用 mssql
 * （nodejs/AGENTS.md 第 13 节）。
 */
import { createConnection, type Connection, type ConnectionOptions } from 'mysql2/promise';
import pg from 'pg';

import type { MetaDialect } from '../codegen/meta/meta.js';

/** 连接校验的超时（Java 走 JDBC 驱动的默认值：Connector/J 不限时，pgjdbc 10 秒；同 Go 取 5 秒）。 */
const CONNECT_TIMEOUT_MS = 5_000;

export interface JdbcHost {
  readonly host: string;
  readonly port: number;
}

/** 解析后的 JDBC 地址：只认 `jdbc:mysql://`、`jdbc:postgresql://` 与 `jdbc:sqlserver://`。 */
export interface JdbcUrl {
  readonly kind: MetaDialect;
  readonly hosts: readonly JdbcHost[];
  readonly database: string;
  /** 查询参数（同名取第一个值）；SQL Server 的属性名不分大小写，这里是小写。 */
  readonly params: ReadonlyMap<string, string>;
}

function hexValue(code: number): number {
  if (code >= 0x30 && code <= 0x39) return code - 0x30;
  if (code >= 0x41 && code <= 0x46) return code - 0x41 + 10;
  if (code >= 0x61 && code <= 0x66) return code - 0x61 + 10;
  return -1;
}

/** Go url.QueryUnescape / PathUnescape：`%XX` 不完整或不是十六进制时失败；query 模式下 `+` 为空格。结果按 UTF-8 解释。 */
function unescape(text: string, query: boolean): string | null {
  const bytes = Buffer.from(text, 'utf8');
  const out: number[] = [];
  for (let i = 0; i < bytes.length; i++) {
    const b = bytes[i]!;
    if (b === 0x25) {
      const high = i + 2 < bytes.length ? hexValue(bytes[i + 1]!) : -1;
      const low = i + 2 < bytes.length ? hexValue(bytes[i + 2]!) : -1;
      if (high < 0 || low < 0) {
        return null;
      }
      out.push((high << 4) | low);
      i += 2;
    } else if (b === 0x2b && query) {
      out.push(0x20);
    } else {
      out.push(b);
    }
  }
  return Buffer.from(out).toString('utf8');
}

/** Go url.ParseQuery：按 `&` 分隔，含 `;` 或转义不合法时整体失败；同名参数保留第一个值。 */
function parseQuery(query: string): Map<string, string> | null {
  const params = new Map<string, string>();
  for (const part of query.split('&')) {
    if (part === '') {
      continue;
    }
    if (part.includes(';')) {
      return null;
    }
    const eq = part.indexOf('=');
    const key = unescape(eq < 0 ? part : part.slice(0, eq), true);
    const value = unescape(eq < 0 ? '' : part.slice(eq + 1), true);
    if (key === null || value === null) {
      return null;
    }
    if (!params.has(key)) {
      params.set(key, value);
    }
  }
  return params;
}

/** Go strconv.Atoi 后要求 1–65535：可带 `+`、`-` 号与前导零。 */
function parsePort(text: string): number | null {
  if (!/^[+-]?\d+$/.test(text)) {
    return null;
  }
  const value = Number(text);
  return Number.isSafeInteger(value) && value > 0 && value <= 65535 ? value : null;
}

function splitHostPort(item: string, defaultPort: number): JdbcHost | null {
  let host = item;
  let portText = '';
  if (item.startsWith('[')) {
    const end = item.indexOf(']');
    if (end < 0) {
      return null;
    }
    host = item.slice(1, end);
    portText = item.slice(end + 1);
    if (portText !== '') {
      if (!portText.startsWith(':')) {
        return null;
      }
      portText = portText.slice(1);
    }
  } else {
    const colon = item.lastIndexOf(':');
    if (colon >= 0) {
      host = item.slice(0, colon);
      portText = item.slice(colon + 1);
    }
  }
  if (host === '') {
    host = 'localhost';
  }
  let port = defaultPort;
  if (portText !== '') {
    const parsed = parsePort(portText);
    if (parsed === null) {
      return null;
    }
    port = parsed;
  }
  return { host, port };
}

/**
 * mssql-jdbc 的 `jdbc:sqlserver://主机[:端口][;属性=值]…`：值可以写在花括号里（`}}` 表示一个右花括号），库名取 databaseName 或
 * database。命名实例（`主机\实例`）要查询 SQL Browser，不支持。
 */
function parseSqlServerUrl(rest: string): JdbcUrl | null {
  const [, authority, properties] = /^([^;]*)(.*)$/s.exec(rest) as unknown as [string, string, string];
  const host = /[@\\/,]/.test(authority) ? null : splitHostPort(authority, 1433);
  if (host === null || !/^(?:;\s*(?:[^=;]+=(?:\{(?:[^}]|\}\})*\}|[^;{][^;]*)?\s*)?)*$/.test(properties)) {
    return null;
  }
  const params = new Map<string, string>();
  for (const [, name, quoted, plain] of properties.matchAll(/;\s*([^=;]+)=(?:\{((?:[^}]|\}\})*)\}|([^;]*))/g)) {
    const key = name!.trim().toLowerCase();
    if (!params.has(key)) {
      params.set(key, quoted?.replaceAll('}}', '}') ?? plain!.trim());
    }
  }
  return { kind: 'sqlserver', hosts: [host], database: params.get('databasename') || params.get('database') || '', params };
}

/**
 * `jdbc:类型://主机[:端口][,主机[:端口]…][/库名][?参数]`：主机为空时是 localhost，端口默认 3306、5432；IPv6 主机写在
 * 方括号里。前缀区分大小写、不去空白（DriverManager 找不到接受该地址的驱动时同样失败）。Connector/J 的 `address=(…)`、
 * 带 `用户@` 的主机不支持，按无法连接处理（同 Go）。
 */
export function parseJdbcUrl(raw: string): JdbcUrl | null {
  let kind: JdbcUrl['kind'];
  let rest: string;
  if (raw.startsWith('jdbc:sqlserver://')) {
    return parseSqlServerUrl(raw.slice('jdbc:sqlserver://'.length));
  }
  if (raw.startsWith('jdbc:mysql://')) {
    kind = 'mysql';
    rest = raw.slice('jdbc:mysql://'.length);
  } else if (raw.startsWith('jdbc:postgresql://')) {
    kind = 'postgresql';
    rest = raw.slice('jdbc:postgresql://'.length);
  } else {
    return null;
  }
  const defaultPort = kind === 'mysql' ? 3306 : 5432;
  const question = rest.indexOf('?');
  const params = parseQuery(question < 0 ? '' : rest.slice(question + 1));
  if (params === null) {
    return null;
  }
  rest = question < 0 ? rest : rest.slice(0, question);
  const slash = rest.indexOf('/');
  const authority = slash < 0 ? rest : rest.slice(0, slash);
  const database = unescape(slash < 0 ? '' : rest.slice(slash + 1), false);
  if (database === null || /[@()]/.test(authority)) {
    return null;
  }
  const hosts: JdbcHost[] = [];
  for (const item of authority.split(',')) {
    const host = splitHostPort(item, defaultPort);
    if (host === null) {
      return null;
    }
    hosts.push(host);
  }
  return { kind, hosts, database, params };
}

type MySqlTls = 'disabled' | 'preferred' | 'required' | 'verify';

/**
 * Connector/J 的 sslMode（默认 PREFERRED；旧参数 useSSL=false 即 DISABLED、useSSL=true 即 REQUIRED）。PREFERRED 先试 TLS
 * （不校验证书），服务端不支持 TLS 时改用明文；REQUIRED 不校验证书；VERIFY_CA、VERIFY_IDENTITY 都校验证书链与主机名
 * （比 VERIFY_CA 严格，同 Go）。
 */
export function mysqlTls(params: ReadonlyMap<string, string>): MySqlTls {
  let mode = (params.get('sslMode') ?? '').toUpperCase();
  if (mode === '') {
    switch ((params.get('useSSL') ?? '').toLowerCase()) {
      case 'false':
        mode = 'DISABLED';
        break;
      case 'true':
        mode = 'REQUIRED';
        break;
      default:
        mode = 'PREFERRED';
    }
  }
  switch (mode) {
    case 'DISABLED':
      return 'disabled';
    case 'REQUIRED':
      return 'required';
    case 'VERIFY_CA':
    case 'VERIFY_IDENTITY':
      return 'verify';
    default:
      return 'preferred';
  }
}

function withTimeout<T>(work: Promise<T>, ms: number, onTimeout: () => void): Promise<T> {
  let timer: NodeJS.Timeout | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      onTimeout();
      reject(new Error(`连接数据源超时（${ms} 毫秒）`));
    }, ms);
  });
  return Promise.race([work, timeout]).finally(() => clearTimeout(timer));
}

async function connectMySql(url: JdbcUrl, host: JdbcHost, username: string, password: string, ssl: ConnectionOptions['ssl']): Promise<Connection> {
  const options: ConnectionOptions = {
    host: host.host,
    port: host.port,
    user: username,
    password,
    connectTimeout: CONNECT_TIMEOUT_MS,
    supportBigNumbers: true,
    bigNumberStrings: true,
    dateStrings: true,
  };
  if (url.database !== '') {
    options.database = url.database;
  }
  if (ssl !== undefined) {
    options.ssl = ssl;
  }
  const connecting = createConnection(options);
  const connection = await withTimeout(connecting, CONNECT_TIMEOUT_MS, () => {
    // 超时后连接仍可能建立：建立后立即关闭
    void connecting.then((late) => late.destroy()).catch(() => undefined);
  });
  try {
    await withTimeout(connection.ping(), CONNECT_TIMEOUT_MS, () => connection.destroy());
  } catch (error) {
    connection.destroy();
    throw error;
  }
  return connection;
}

/** 按 sslMode 连接一个 MySQL 主机并 ping；PREFERRED 时服务端不支持 TLS 改用明文。 */
async function openMySql(url: JdbcUrl, host: JdbcHost, username: string, password: string): Promise<Connection> {
  switch (mysqlTls(url.params)) {
    case 'disabled':
      return connectMySql(url, host, username, password, undefined);
    case 'required':
      return connectMySql(url, host, username, password, { rejectUnauthorized: false });
    case 'verify':
      return connectMySql(url, host, username, password, { rejectUnauthorized: true });
    case 'preferred':
      try {
        return await connectMySql(url, host, username, password, { rejectUnauthorized: false });
      } catch (error) {
        if ((error as { code?: string }).code === 'HANDSHAKE_NO_SSL_SUPPORT') {
          return connectMySql(url, host, username, password, undefined);
        }
        throw error;
      }
  }
}

type PgSsl = false | { rejectUnauthorized: boolean; checkServerIdentity?: () => undefined };

/**
 * pgjdbc 的 sslmode（默认 prefer；只写 ssl=true 时为 verify-full，同 Go）换成 pg 的 ssl 选项，按尝试顺序给出：prefer 先 TLS
 * （不校验证书）、服务端不支持 TLS 时改用明文，allow 先明文、被拒再 TLS；require 不校验证书；verify-ca 只校验证书链，
 * verify-full 还校验主机名。其它取值为 null（连不上，pgx 同样拒绝）。
 */
export function pgSslAttempts(params: ReadonlyMap<string, string>): PgSsl[] | null {
  let mode = params.get('sslmode') ?? '';
  if (mode === '') {
    mode = (params.get('ssl') ?? '').toLowerCase() === 'true' ? 'verify-full' : 'prefer';
  }
  switch (mode) {
    case 'disable':
      return [false];
    case 'allow':
      return [false, { rejectUnauthorized: false }];
    case 'prefer':
      return [{ rejectUnauthorized: false }, false];
    case 'require':
      return [{ rejectUnauthorized: false }];
    case 'verify-ca':
      return [{ rejectUnauthorized: true, checkServerIdentity: () => undefined }];
    case 'verify-full':
      return [{ rejectUnauthorized: true }];
    default:
      return null;
  }
}

/**
 * currentSchema 作为启动参数 `options` 里的 `-c search_path=值`（pg 只能经 options 带 search_path；Go 用 pgx 的 RuntimeParams
 * 把整个值作为一个参数）。服务端 `pg_split_opts` 按 C `isspace`（空格、`\t`、`\n`、`\v`、`\f`、`\r`）切分 options、反斜杠
 * 转义下一个字节，所以值里的反斜杠与各种空白都加反斜杠，整个值仍是一个参数，原样交给 search_path（如 `public, "销售 数据"`）。
 * 修订前只转义反斜杠与空格，带制表符等空白的合法 schema 名在空白处被拆开，search_path 只拿到前半截（如 `"it`），
 * 连接报 invalid value for parameter "search_path"（PostgreSQL 17 实测，test/integration/jdbc-current-schema.it.ts）。
 */
export function searchPathOption(schema: string): string {
  return `-c search_path=${schema.replace(/[\\ \t\n\v\f\r]/g, '\\$&')}`;
}

/**
 * 连接一个 PostgreSQL 主机并执行 `SELECT 1`：currentSchema 作为 search_path、ApplicationName 作为 application_name 随启动参数
 * 发送，其余参数不转换（同 Go）；库名为空时与 pgjdbc 一样用用户名。
 */
async function openPostgres(url: JdbcUrl, host: JdbcHost, username: string, password: string): Promise<pg.Client> {
  const attempts = pgSslAttempts(url.params);
  if (attempts === null) {
    throw new Error('不支持的 sslmode');
  }
  const schema = url.params.get('currentSchema') ?? '';
  const applicationName = url.params.get('ApplicationName') ?? '';
  let lastError: unknown = null;
  for (const ssl of attempts) {
    const client = new pg.Client({
      host: host.host,
      port: host.port,
      user: username,
      password,
      database: url.database === '' ? username : url.database,
      ssl,
      connectionTimeoutMillis: CONNECT_TIMEOUT_MS,
      ...(schema === '' ? {} : { options: searchPathOption(schema) }),
      ...(applicationName === '' ? {} : { application_name: applicationName }),
    });
    // 连接建立后的意外错误（如服务端断开）只让后续语句失败，不成为进程级的未处理事件
    client.on('error', () => undefined);
    try {
      await withTimeout(client.connect(), CONNECT_TIMEOUT_MS, () => void client.end().catch(() => undefined));
      await withTimeout(client.query('SELECT 1'), CONNECT_TIMEOUT_MS, () => void client.end().catch(() => undefined));
      return client;
    } catch (error) {
      await client.end().catch(() => undefined);
      lastError = error;
    }
  }
  throw lastError instanceof Error ? lastError : new Error('连接 PostgreSQL 失败');
}

/** 外部数据源的连接（代码生成读取表结构用）：按列别名取值的查询与关闭。 */
export interface JdbcConnection {
  readonly dialect: MetaDialect;
  /** 执行查询；MySQL 用 `?` 占位，PostgreSQL 用 `$n`，SQL Server 用 `@n`（从 0 起）。 */
  query(sql: string, params: readonly unknown[]): Promise<Array<Record<string, unknown>>>;
  /** 关闭连接，不抛错。 */
  close(): Promise<void>;
}

/** mssql-jdbc 的 encrypt（默认 true）与 trustServerCertificate（默认 false）照样转换，其余属性不转换；库名为空时进入登录名的默认库。 */
async function openSqlServer(url: JdbcUrl, host: JdbcHost, username: string, password: string): Promise<JdbcConnection> {
  const { default: mssql } = await import('mssql');
  const pool = new mssql.ConnectionPool({
    server: host.host,
    port: host.port,
    user: username,
    password,
    ...(url.database === '' ? {} : { database: url.database }),
    connectionTimeout: CONNECT_TIMEOUT_MS,
    pool: { max: 1 },
    options: {
      // mssql-jdbc 与 e2e 启动脚本都接受 encrypt=disable。Node mssql 只收布尔值，按 JDBC 语义将
      // disable/no/optional 视为明文连接，避免数据源校验把可用的 SQL Server 主库判为不可连接。
      encrypt: !['false', 'disable', 'no', 'optional'].includes((url.params.get('encrypt') ?? '').toLowerCase()),
      trustServerCertificate: url.params.get('trustservercertificate')?.toLowerCase() === 'true',
    },
  });
  // 连接建立后的意外错误只让后续语句失败，不成为进程级的未处理事件
  pool.on('error', () => undefined);
  await pool.connect();
  return {
    dialect: 'sqlserver',
    query: async (sql, params) => {
      const request = pool.request();
      params.forEach((value, index) => request.input(String(index), value));
      return (await request.query<Record<string, unknown>>(sql)).recordset;
    },
    close: () => pool.close().catch(() => undefined),
  };
}

async function openHost(url: JdbcUrl, host: JdbcHost, username: string, password: string): Promise<JdbcConnection> {
  if (url.kind === 'sqlserver') {
    return openSqlServer(url, host, username, password);
  }
  if (url.kind === 'postgresql') {
    const client = await openPostgres(url, host, username, password);
    return {
      dialect: 'postgresql',
      query: async (sql, params) => (await client.query(sql, [...params])).rows as Array<Record<string, unknown>>,
      close: () => client.end().catch(() => undefined),
    };
  }
  const connection: Connection = await openMySql(url, host, username, password);
  return {
    dialect: 'mysql',
    query: async (sql, params) => {
      const [rows] = await connection.query(sql, [...params]);
      return rows as Array<Record<string, unknown>>;
    },
    close: () => connection.end().catch(() => connection.destroy()),
  };
}

/** JdbcUtils#isConnectionOK：能建立连接即为成功，任何错误都按失败。多个主机依次尝试。 */
export async function isConnectionOk(rawUrl: string, username: string, password: string): Promise<boolean> {
  const url = parseJdbcUrl(rawUrl);
  if (url === null) {
    return false;
  }
  for (const host of url.hosts) {
    try {
      const connection = await openHost(url, host, username, password);
      await connection.close();
      return true;
    } catch {
      // 下一个主机
    }
  }
  return false;
}

/**
 * 按 JDBC 地址打开一个外部数据源的连接（代码生成读取表结构用，用完由调用方关闭）。多个主机依次尝试，第一个能连上的
 * 为准；地址不支持或都连不上时抛错（Java 由 MyBatis Plus Generator 建连失败，按系统异常处理）。
 */
export async function openJdbc(rawUrl: string, username: string, password: string): Promise<JdbcConnection> {
  const url = parseJdbcUrl(rawUrl);
  if (url === null) {
    throw new Error('不支持的 JDBC 地址（只支持 jdbc:mysql://、jdbc:postgresql://、jdbc:sqlserver://）');
  }
  let lastError: unknown = null;
  for (const host of url.hosts) {
    try {
      return await openHost(url, host, username, password);
    } catch (error) {
      lastError = error;
    }
  }
  throw new Error('连接数据源失败', { cause: lastError });
}

/** 主库展示时保留的连接参数（不含证书、密钥路径等），其余参数与密码不展示（同 Go）。 */
const MASTER_PARAMS = ['ssl-mode', 'sslmode', 'charset', 'collation', 'timezone', 'application_name'];

/** Go url.QueryEscape：保留 `A-Za-z0-9-_.~`，空格为 `+`，其余按 UTF-8 字节写成 `%XX`。 */
function queryEscape(text: string): string {
  let out = '';
  for (const b of Buffer.from(text, 'utf8')) {
    const char = String.fromCharCode(b);
    if (/[A-Za-z0-9\-_.~]/.test(char)) {
      out += char;
    } else if (b === 0x20) {
      out += '+';
    } else {
      out += `%${b.toString(16).toUpperCase().padStart(2, '0')}`;
    }
  }
  return out;
}

/** 编号 0 的主库：Java 展示 spring.datasource.dynamic 主库的原始 JDBC 地址与用户名。 */
export interface MasterDataSource {
  readonly url: string;
  readonly username: string;
}

/**
 * 本服务的 `mysql://用户:密码@主机:端口/库名?参数` 转成 `jdbc:mysql://主机:端口/库名[?白名单参数]` 与用户名（同 Go），
 * `postgres://`、`postgresql://` 同样转成 `jdbc:postgresql://…`，`sqlserver://` 转成
 * `jdbc:sqlserver://主机:端口;databaseName=库名[;encrypt=…][;trustServerCertificate=…]`。其它协议或解析失败时为 null（列表不含主库）。
 */
export function masterDataSource(raw: string): MasterDataSource | null {
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    return null;
  }
  const kind = { 'mysql:': 'mysql', 'mariadb:': 'mysql', 'postgres:': 'postgresql', 'postgresql:': 'postgresql', 'sqlserver:': 'sqlserver' }[
    parsed.protocol
  ];
  if (kind === undefined || parsed.host === '') {
    return null;
  }
  let url = `jdbc:${kind}://${parsed.host}${parsed.pathname}`;
  const kept: string[] = [];
  for (const key of MASTER_PARAMS) {
    for (const value of parsed.searchParams.getAll(key)) {
      kept.push(`${key}=${queryEscape(value)}`);
    }
  }
  if (kept.length > 0) {
    url += `?${kept.join('&')}`;
  }
  if (kind === 'sqlserver') {
    url = `jdbc:sqlserver://${parsed.host};databaseName=${decodeURIComponent(parsed.pathname.slice(1))}`;
    for (const key of ['encrypt', 'trustServerCertificate']) {
      const value = parsed.searchParams.get(key);
      url += value === null ? '' : `;${key}=${value}`;
    }
  }
  let username = parsed.username;
  try {
    username = decodeURIComponent(username);
  } catch {
    // 保留原文
  }
  return { url, username };
}
