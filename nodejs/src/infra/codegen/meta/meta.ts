/**
 * 读取数据库表结构，对应 Java DatabaseTableServiceImpl（MyBatis Plus Generator 3.5.18.1 基于 JDBC DatabaseMetaData）。
 *
 * 经 information_schema 读取当前库（DATABASE()）的普通表，JDBC 类型名与 Connector/J（useInformationSchema=true、
 * tinyInt1isBit=true、yearIsDateType=true）报告的一致，Java 类型按 Generator 的 TypeRegistry（DateType.TIME_PACK）换算；
 * 对照结果是 Java 读取同一批 MySQL 8.4 表的实测（e2e/nodejs/fixtures/codegen_mysql_meta.json，与 Go、Rust 共用）。
 *
 * PostgreSQL（编号 0 的主库，或 `jdbc:postgresql://` 的其它数据源）经 pg_catalog 读取当前 schema（current_schema()，外部数据源
 * 由 currentSchema 决定）的普通表与分区表，JDBC 类型名与 pgjdbc 42.7.14 getColumns 报告的一致（照 Go
 * internal/infra/codegen/meta.go 的 postgresJDBCType、postgresLength）。
 *
 * SQL Server 上 Java 改用 Generator 的 SQLQuery：读系统视图，Java 类型按列的类型名换算（{@link sqlServerJavaType}）。其它 JDBC 地址
 * 连不上（nodejs/AGENTS.md 第 13 节）。
 */
import { Script } from 'node:vm';

import { SystemError } from '../../../framework/common/exception/service-exception.js';
import { isJavaWhitespace } from '../../../framework/common/util/string/string.js';
import { underlineToCamel } from './naming.js';

/** 列表时排除的表名（Java StrategyConfig.addExclude）：工作流、定时任务、Oracle 系统表与带 `$` 的表。 */
export const EXCLUDE_TABLES = [
  String.raw`ACT_[\S\s]+|QRTZ_[\S\s]+|FLW_[\S\s]+|act_[\S\s]+|qrtz_[\S\s]+|flw_[\S\s]+`,
  String.raw`IMPDP_[\S\s]+|ALL_[\S\s]+|HS_[\S\s]+|impdp_[\S\s]+|all_[\S\s]+|hs_[\S\s]+`,
  String.raw`[\S\s]+\$[\S\s]+|[\S\s]+\$`,
];

/** 表（名称与注释）。 */
export interface DbTable {
  name: string;
  comment: string;
}

/** 字段，对应 Generator TableField 里代码生成用到的部分。 */
export interface DbField {
  name: string;
  /** JdbcType#name()，如 BIGINT、VARCHAR。 */
  jdbcType: string;
  /** DbColumnType#getType()，如 Long、String。 */
  javaType: string;
  propertyName: string;
  nullable: boolean;
  keyFlag: boolean;
  comment: string;
}

/** 表结构，对应 Generator TableInfo。 */
export interface DbTableInfo {
  name: string;
  comment: string;
  havePrimaryKey: boolean;
  fields: DbField[];
}

/** 在一个数据源连接上执行查询，返回按列别名取值的行。 */
export type MetaQuery = (sql: string, params: readonly unknown[]) => Promise<Array<Record<string, unknown>>>;

function text(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  return Buffer.isBuffer(value) ? value.toString('utf8') : String(value);
}

/** DatabaseMetaDataWrapper#formatComment：空白注释（MP StringUtils.isBlank，Character#isWhitespace）为空串，`\r\n` 换成制表符。 */
export function formatComment(comment: string | null): string {
  if (comment === null || Array.from(comment).every((char) => isJavaWhitespace(char.codePointAt(0) ?? 0))) {
    return '';
  }
  return comment.replaceAll('\r\n', '\t');
}

/**
 * StrategyConfig#tableNameMatches：忽略大小写相等，或把配置的名字当正则全匹配；不是合法正则时抛错。开头的内联标志（如 `(?i)`）
 * 换成 JavaScript 的 `(?i:…)`，其余 Java 专有的写法不转换：占有量词、原子组抛错；`\Q…\E`、`\p{Alpha}`、`\A` 等按 JavaScript 的
 * 含义匹配，一般匹配不到。反过来，落单的 `{` Java 抛错，JavaScript 当普通字符。
 */
export function tableNameMatches(pattern: string, table: string): boolean {
  if (pattern.toLowerCase() === table.toLowerCase()) {
    return true;
  }
  const source = pattern.replace(/^\(\?([ims]+)\)([\s\S]*)$/, '(?$1:$2)');
  return new RegExp(`^(?:${source})$`).test(table);
}

/** 一次请求按正则匹配表名的总时限。Java 不限时，但只占住该请求的线程；这里回溯过多会占住整个进程。 */
const MATCH_TIMEOUT_MS = 1_000;
const MATCH = new Script('tables.filter((table) => patterns.some((pattern) => matches(pattern, table.name)))');

/** MySQL 列的 JDBC 类型名（Connector/J MysqlType 对应的 java.sql.Types）。 */
export function mysqlJdbcType(dataType: string, columnType: string): string {
  switch (dataType) {
    case 'bit':
      return 'BIT';
    case 'tinyint':
      return columnType.startsWith('tinyint(1)') ? 'BIT' : 'TINYINT';
    case 'smallint':
      return 'SMALLINT';
    case 'mediumint':
    case 'int':
    case 'integer':
      return 'INTEGER';
    case 'bigint':
      return 'BIGINT';
    case 'float':
      return 'REAL';
    case 'double':
    case 'real':
      return 'DOUBLE';
    case 'decimal':
    case 'numeric':
      return 'DECIMAL';
    case 'date':
    case 'year':
      return 'DATE';
    case 'datetime':
    case 'timestamp':
      return 'TIMESTAMP';
    case 'time':
      return 'TIME';
    case 'char':
    case 'enum':
    case 'set':
      return 'CHAR';
    case 'varchar':
    case 'tinytext':
      return 'VARCHAR';
    case 'text':
    case 'mediumtext':
    case 'longtext':
    case 'json':
      return 'LONGVARCHAR';
    case 'binary':
      return 'BINARY';
    case 'varbinary':
    case 'tinyblob':
      return 'VARBINARY';
    case 'blob':
    case 'mediumblob':
    case 'longblob':
      return 'LONGVARBINARY';
    case 'geometry':
    case 'point':
    case 'linestring':
    case 'polygon':
    case 'multipoint':
    case 'multilinestring':
    case 'multipolygon':
    case 'geometrycollection':
    case 'geomcollection':
      return 'BINARY';
    default:
      return 'OTHER';
  }
}

/** Generator TypeRegistry#getColumnType（DateType.TIME_PACK）。 */
export function javaTypeOf(jdbcType: string, length: number, scale: number): string {
  switch (jdbcType) {
    case 'BIT':
      return length > 1 ? 'byte[]' : 'Boolean';
    case 'BOOLEAN':
      return 'Boolean';
    case 'TINYINT':
      return 'Byte';
    case 'SMALLINT':
      return 'Short';
    case 'INTEGER':
      return 'Integer';
    case 'BIGINT':
      return 'Long';
    case 'FLOAT':
    case 'REAL':
    case 'DOUBLE':
      return 'Double';
    case 'DECIMAL':
    case 'NUMERIC':
      if (scale > 0 || length > 18) {
        return 'BigDecimal';
      }
      return length > 9 ? 'Long' : length > 4 ? 'Integer' : 'Short';
    case 'DATE':
      return 'LocalDate';
    case 'TIME':
      return 'LocalTime';
    case 'TIMESTAMP':
      return 'LocalDateTime';
    case 'CHAR':
    case 'VARCHAR':
    case 'LONGVARCHAR':
    case 'NCHAR':
    case 'NVARCHAR':
    case 'LONGNVARCHAR':
    case 'CLOB':
    case 'NCLOB':
      return 'String';
    case 'BINARY':
    case 'VARBINARY':
    case 'LONGVARBINARY':
    case 'BLOB':
      return 'byte[]';
    default:
      return 'Object';
  }
}

/**
 * PostgreSQL 列的 JDBC 类型名（pgjdbc getColumns 的 DATA_TYPE）：域、复合、枚举按 typtype 判断，数组按 typcategory，其余按
 * 内置类型名（TypeInfoCache），未知类型为 OTHER。
 */
export function postgresJdbcType(typeName: string, typtype: string, category: string): string {
  switch (typtype) {
    case 'c':
      return 'STRUCT';
    case 'd':
      return 'DISTINCT';
    case 'e':
      return 'VARCHAR';
  }
  if (category === 'A') {
    return 'ARRAY';
  }
  switch (typeName) {
    case 'int2':
      return 'SMALLINT';
    case 'int4':
      return 'INTEGER';
    case 'int8':
    case 'oid':
      return 'BIGINT';
    case 'money':
    case 'float8':
      return 'DOUBLE';
    case 'numeric':
      return 'NUMERIC';
    case 'float4':
      return 'REAL';
    case 'char':
    case 'bpchar':
      return 'CHAR';
    case 'varchar':
    case 'text':
    case 'name':
      return 'VARCHAR';
    case 'bytea':
      return 'BINARY';
    case 'bool':
    case 'bit':
      return 'BIT';
    case 'date':
      return 'DATE';
    case 'time':
    case 'timetz':
      return 'TIME';
    case 'timestamp':
    case 'timestamptz':
      return 'TIMESTAMP';
    case 'xml':
      return 'SQLXML';
    default:
      return 'OTHER';
  }
}

/**
 * pgjdbc 报告的 COLUMN_SIZE、DECIMAL_DIGITS 中代码生成用到的部分：bool 长度 1，bit(n) 长度 n，numeric(p,s) 为 (p, s)，
 * 不带精度的 numeric 为 (0, 0)。其它类型的长度不影响 Java 类型，记为 0。
 */
export function postgresLength(typeName: string, typmod: number): [number, number] {
  if (typeName === 'bool') {
    return [1, 0];
  }
  if (typeName === 'bit') {
    return [Math.max(typmod, 0), 0];
  }
  if (typeName === 'numeric' && typmod >= 4) {
    const mod = typmod - 4;
    return [(mod >> 16) & 0xffff, mod & 0xffff];
  }
  return [0, 0];
}

/** SQL Server 列的 JDBC 类型名：mssql-jdbc getColumns 的 DATA_TYPE。 */
export function sqlServerJdbcType(typeName: string): string {
  switch (typeName) {
    case 'bit':
    case 'tinyint':
    case 'smallint':
    case 'bigint':
    case 'real':
    case 'numeric':
    case 'date':
    case 'time':
    case 'datetimeoffset':
    case 'char':
    case 'varchar':
    case 'nchar':
    case 'nvarchar':
    case 'binary':
    case 'varbinary':
      return typeName.toUpperCase();
    case 'int':
      return 'INTEGER';
    case 'float':
      return 'DOUBLE';
    case 'decimal':
    case 'money':
    case 'smallmoney':
      return 'DECIMAL';
    case 'datetime':
    case 'datetime2':
    case 'smalldatetime':
      return 'TIMESTAMP';
    case 'uniqueidentifier':
      return 'CHAR';
    case 'text':
      return 'LONGVARCHAR';
    case 'ntext':
    case 'xml':
      return 'LONGNVARCHAR';
    case 'timestamp':
      return 'BINARY';
    case 'image':
      return 'LONGVARBINARY';
    default:
      return 'OTHER';
  }
}

/**
 * SQL Server 列的 Java 类型：照 Generator 3.5.18.1 的 SqlServerTypeConvert，按类型名包含的文字依次匹配（DateType.TIME_PACK）。所以
 * tinyint 是 Integer，decimal 是 Double，行版本号 timestamp 是 LocalDateTime，与其它数据库不同。
 */
export function sqlServerJavaType(typeName: string): string {
  const RULES: ReadonlyArray<readonly [readonly string[], string]> = [
    [['char', 'xml', 'text'], 'String'],
    [['bigint'], 'Long'],
    [['int'], 'Integer'],
    [['date', 'time'], typeName === 'date' ? 'LocalDate' : typeName === 'time' ? 'LocalTime' : 'LocalDateTime'],
    [['bit'], 'Boolean'],
    [['decimal', 'numeric'], 'Double'],
    [['money'], 'BigDecimal'],
    [['binary', 'image'], 'byte[]'],
    [['float', 'real'], 'Float'],
  ];
  return RULES.find(([names]) => names.some((name) => typeName.includes(name)))?.[1] ?? 'String';
}

/** Java Comparator.comparing(TableInfo::getName)：String#compareTo 按 UTF-16 码元比较，与 JavaScript 的字符串比较相同。 */
export function sortByName<T extends { name: string }>(tables: T[]): T[] {
  return tables.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
}

/** 表结构读取的方言。 */
export type MetaDialect = 'mysql' | 'postgresql' | 'sqlserver';

/** 各方言列出当前库（或 schema）普通表的语句。 */
const TABLES_SQL: Readonly<Record<MetaDialect, string>> = {
  mysql:
    'SELECT CAST(TABLE_NAME AS CHAR) AS name, CAST(TABLE_COMMENT AS CHAR) AS comment ' +
    "FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'",
  postgresql:
    "SELECT c.relname::text AS name, obj_description(c.oid, 'pg_class') AS comment " +
    'FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
    "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p')",
  // Generator 的 SqlServerQuery 连视图一起读，再去掉注释含 VIEW 的（skipView 只看注释）
  sqlserver:
    'SELECT CAST(so.name AS NVARCHAR(500)) AS name, CAST(sep.value AS NVARCHAR(500)) AS comment FROM sysobjects so ' +
    "LEFT JOIN sys.extended_properties sep ON sep.major_id = so.id AND sep.minor_id = 0 WHERE so.xtype = 'U' OR so.xtype = 'V'",
};

/** 一个数据源连接上的表结构读取。 */
export class MetaReader {
  /** 剩余的正则匹配时间，一次导入的多个表名共用。 */
  private matchMs = MATCH_TIMEOUT_MS;

  constructor(
    private readonly query: MetaQuery,
    private readonly dialect: MetaDialect = 'mysql',
  ) {}

  /** 当前库的全部普通表，不排除任何表。 */
  async allTables(): Promise<DbTable[]> {
    const rows = await this.query(TABLES_SQL[this.dialect], []);
    const tables = rows.map((row) => ({ name: text(row.name) ?? '', comment: formatComment(text(row.comment)) }));
    return this.dialect === 'sqlserver' ? tables.filter((table) => !table.comment.toUpperCase().includes('VIEW')) : tables;
  }

  /** DatabaseTableServiceImpl#getTableList0(id, null)：排除系统表后按表名排序（不读取字段）。 */
  async listTables(): Promise<DbTable[]> {
    const all = await this.allTables();
    return sortByName(all.filter((table) => !EXCLUDE_TABLES.some((pattern) => tableNameMatches(pattern, table.name))));
  }

  /**
   * DatabaseTableServiceImpl#getTable：按名匹配（忽略大小写相等或正则全匹配）后排序取第一张，没有时为 null。名字为空时同列表，
   * 排除系统表；Generator 的 addInclude 按逗号把名字分成多个，一个也没有时不过滤。
   */
  async getTable(name: string | null): Promise<DbTableInfo | null> {
    const patterns = (name ?? '').split(',').filter((pattern) => pattern !== '');
    const all = name === null || name === '' ? await this.listTables() : await this.allTables();
    const table = sortByName(patterns.length === 0 ? all : this.includeTables(all, patterns))[0];
    if (table === undefined) {
      return null;
    }
    // Generator 以小写列名为键收集字段，忽略大小写重名时后一列覆盖前一列（位置不变）
    const fields: DbField[] = [];
    const columns = await this.fieldsOf(table.name);
    for (const field of columns) {
      const index = fields.findIndex((item) => item.name.toLowerCase() === field.name.toLowerCase());
      if (index >= 0) {
        fields[index] = field;
      } else {
        fields.push(field);
      }
    }
    return { name: table.name, comment: table.comment, havePrimaryKey: fields.some((field) => field.keyFlag), fields };
  }

  /**
   * StrategyConfig#matchIncludeTable：匹配任一名字的表。名字不是合法正则（PatternSyntaxException）或匹配超时按系统异常。只含字母、
   * 数字、下划线的名字没有正则写法，直接比较，不占匹配时间。
   */
  private includeTables(tables: DbTable[], patterns: readonly string[]): DbTable[] {
    if (patterns.every((pattern) => /^\w+$/.test(pattern))) {
      return tables.filter((table) => patterns.some((pattern) => tableNameMatches(pattern, table.name)));
    }
    const start = performance.now();
    try {
      const timeout = Math.max(1, Math.ceil(this.matchMs));
      return MATCH.runInNewContext({ tables, patterns, matches: tableNameMatches }, { timeout }) as DbTable[];
    } catch (error) {
      throw new SystemError('导入的表名无法按正则匹配', { cause: error });
    } finally {
      this.matchMs -= performance.now() - start;
    }
  }

  private fieldsOf(table: string): Promise<DbField[]> {
    switch (this.dialect) {
      case 'postgresql':
        return this.postgresFields(table);
      case 'sqlserver':
        return this.sqlServerFields(table);
      case 'mysql':
        return this.mysqlFields(table);
    }
  }

  /** SQL Server 表的字段，按列顺序；注释取列的扩展属性（同 Generator SqlServerQuery，不按属性名过滤）。 */
  private async sqlServerFields(table: string): Promise<DbField[]> {
    const rows = await this.query(
      'SELECT b.name AS name, t.name AS type_name, b.is_nullable AS nullable, CAST(c.value AS NVARCHAR(500)) AS comment, ' +
        'CASE WHEN EXISTS (SELECT 1 FROM sys.indexes i JOIN sys.index_columns k ON k.object_id = i.object_id AND k.index_id = i.index_id ' +
        'WHERE i.object_id = b.object_id AND i.is_primary_key = 1 AND k.column_id = b.column_id) THEN 1 ELSE 0 END AS key_flag ' +
        'FROM sys.objects a JOIN sys.columns b ON b.object_id = a.object_id JOIN sys.types t ON t.user_type_id = b.user_type_id ' +
        'LEFT JOIN sys.extended_properties c ON c.class = 1 AND c.major_id = b.object_id AND c.minor_id = b.column_id ' +
        "WHERE a.type IN ('U', 'V') AND a.name = @0 AND t.name <> 'sysname' ORDER BY b.column_id",
      [table],
    );
    return rows.map((row) => {
      const name = text(row.name) ?? '';
      const typeName = (text(row.type_name) ?? '').toLowerCase();
      return {
        name,
        jdbcType: sqlServerJdbcType(typeName),
        javaType: sqlServerJavaType(typeName),
        propertyName: underlineToCamel(name),
        nullable: row.nullable === true,
        keyFlag: row.key_flag === 1,
        comment: formatComment(text(row.comment)),
      };
    });
  }

  /** MySQL 表的字段，按列顺序。 */
  private async mysqlFields(table: string): Promise<DbField[]> {
    const keyRows = await this.query(
      'SELECT CAST(COLUMN_NAME AS CHAR) AS name FROM information_schema.KEY_COLUMN_USAGE ' +
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? AND CONSTRAINT_NAME = 'PRIMARY'",
      [table],
    );
    const keys = new Set(keyRows.map((row) => text(row.name)));
    const rows = await this.query(
      'SELECT CAST(COLUMN_NAME AS CHAR) AS name, CAST(DATA_TYPE AS CHAR) AS dataType, CAST(COLUMN_TYPE AS CHAR) AS columnType, ' +
        'CAST(IS_NULLABLE AS CHAR) AS nullable, CAST(COLUMN_COMMENT AS CHAR) AS comment, ' +
        'CAST(NUMERIC_PRECISION AS SIGNED) AS numericPrecision, CAST(NUMERIC_SCALE AS SIGNED) AS numericScale ' +
        'FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? ORDER BY ORDINAL_POSITION',
      [table],
    );
    return rows.map((row) => {
      const name = text(row.name) ?? '';
      const dataType = (text(row.dataType) ?? '').toLowerCase();
      const columnType = (text(row.columnType) ?? '').toLowerCase();
      const jdbcType = mysqlJdbcType(dataType, columnType);
      const length = jdbcType === 'BIT' && dataType === 'tinyint' ? 1 : Number(text(row.numericPrecision) ?? 0);
      return {
        name,
        jdbcType,
        javaType: javaTypeOf(jdbcType, length, Number(text(row.numericScale) ?? 0)),
        propertyName: underlineToCamel(name),
        nullable: text(row.nullable) === 'YES',
        keyFlag: keys.has(name),
        comment: formatComment(text(row.comment)),
      };
    });
  }

  /** PostgreSQL 表（当前 schema）的字段，按列顺序；跳过已删除的列。非空包括域上的 NOT NULL（同 pgjdbc）。 */
  private async postgresFields(table: string): Promise<DbField[]> {
    const rows = await this.query(
      'SELECT a.attname::text AS name, t.typname::text AS type_name, t.typtype::text AS typtype, t.typcategory::text AS category, ' +
        "a.atttypmod AS typmod, (a.attnotnull OR (t.typtype = 'd' AND t.typnotnull)) AS not_null, " +
        'col_description(c.oid, a.attnum) AS comment, ' +
        'EXISTS (SELECT 1 FROM pg_catalog.pg_index i WHERE i.indrelid = c.oid AND i.indisprimary AND a.attnum = ANY (i.indkey)) AS key_flag ' +
        'FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
        'JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid JOIN pg_catalog.pg_type t ON t.oid = a.atttypid ' +
        'WHERE n.nspname = current_schema() AND c.relname = $1 AND a.attnum > 0 AND NOT a.attisdropped ' +
        'ORDER BY a.attnum',
      [table],
    );
    return rows.map((row) => {
      const name = text(row.name) ?? '';
      const typeName = text(row.type_name) ?? '';
      const jdbcType = postgresJdbcType(typeName, text(row.typtype) ?? '', text(row.category) ?? '');
      const [length, scale] = postgresLength(typeName, Number(text(row.typmod) ?? -1));
      return {
        name,
        jdbcType,
        javaType: javaTypeOf(jdbcType, length, scale),
        propertyName: underlineToCamel(name),
        nullable: row.not_null !== true,
        keyFlag: row.key_flag === true,
        comment: formatComment(text(row.comment)),
      };
    });
  }
}

/**
 * yudao JdbcUtils#getDbType（MyBatis Plus 3.5.18 的识别顺序；HighGo、openGauss、GaussDB 归为 PostgreSQL），结果是
 * DbType 枚举名。
 */
export function dbTypeOfUrl(raw: string): string {
  const url = raw.trim().toLowerCase();
  const has = (...needles: string[]): boolean => needles.some((needle) => url.includes(needle));
  const RULES: ReadonlyArray<readonly [() => boolean, string]> = [
    [() => has(':mysql:', ':cobar:'), 'MYSQL'],
    [() => has(':mariadb:'), 'MARIADB'],
    [() => has(':oracle:'), 'ORACLE'],
    [() => has(':polardb:', ':polardb2:'), 'POLARDB'],
    [() => has(':sqlserver:', ':microsoft:'), has(':jtds') ? 'SQL_SERVER2005' : 'SQL_SERVER'],
    [() => has(':postgresql:'), 'POSTGRE_SQL'],
    [() => has(':hsqldb:'), 'HSQL'],
    [() => has(':db2:'), 'DB2'],
    [() => has(':sqlite:'), 'SQLITE'],
    [() => has(':h2:'), 'H2'],
    [() => has(':lealone:'), 'LEALONE'],
    [() => /:dm\d*:/.test(url), 'DM'],
    [() => has(':xugu:'), 'XU_GU'],
    [() => /:kingbase\d*:/.test(url), 'KINGBASE_ES'],
    [() => has(':phoenix:'), 'PHOENIX'],
    [() => has(':zenith:'), 'GAUSS'],
    [() => has(':gaussdb:'), 'GAUSS_DB'],
    [() => has(':gbase:'), 'GBASE'],
    [() => has(':gbasedbt-sqli:', ':informix-sqli:'), 'GBASE_8S'],
    [() => has(':gbase8s-pg:'), 'GBASE8S_PG'],
    [() => has(':gbase8c:'), 'GBASE_8C'],
    [() => has(':ch:', ':clickhouse:'), 'CLICK_HOUSE'],
    [() => has(':oscar:'), 'OSCAR'],
    [() => has(':sybase:'), 'SYBASE'],
    [() => has(':oceanbase:'), 'OCEAN_BASE'],
    [() => has(':highgo:'), 'HIGH_GO'],
    [() => has(':cubrid:'), 'CUBRID'],
    [() => has(':sundb:'), 'SUNDB'],
    [() => has(':sap:'), 'SAP_HANA'],
    [() => has(':impala:'), 'IMPALA'],
    [() => has(':vertica:'), 'VERTICA'],
    [() => has(':xcloud:'), 'XCloud'],
    [() => has(':firebirdsql:'), 'FIREBIRD'],
    [() => has(':redshift:'), 'REDSHIFT'],
    [() => has(':opengauss:'), 'OPENGAUSS'],
    [() => has(':taos:', ':taos-rs:', ':taos-ws:'), 'TDENGINE'],
    [() => has(':informix'), 'INFORMIX'],
    [() => has(':sinodb'), 'SINODB'],
    [() => has(':uxdb:'), 'UXDB'],
    [() => has(':trino:'), 'TRINO'],
    [() => has(':presto:'), 'PRESTO'],
    [() => has(':derby:'), 'DERBY'],
    [() => has(':vastbase:'), 'VASTBASE'],
    [() => has(':goldendb:'), 'GOLDENDB'],
    [() => has(':duckdb:'), 'DUCKDB'],
    [() => has(':yasdb:'), 'YASDB'],
    [() => has(':hive2:', ':inceptor2:'), 'HIVE2'],
  ];
  const dbType = RULES.find(([matches]) => matches())?.[1] ?? 'OTHER';
  return dbType === 'HIGH_GO' || dbType === 'OPENGAUSS' || dbType === 'GAUSS_DB' ? 'POSTGRE_SQL' : dbType;
}
