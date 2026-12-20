/**
 * 读取数据库表结构，对应 Java DatabaseTableServiceImpl（MyBatis Plus Generator 3.5.18.1 基于 JDBC DatabaseMetaData）。
 *
 * 经 information_schema 读取当前库（DATABASE()）的普通表，JDBC 类型名与 Connector/J（useInformationSchema=true、
 * tinyInt1isBit=true、yearIsDateType=true）报告的一致，Java 类型按 Generator 的 TypeRegistry（DateType.TIME_PACK）换算；
 * 对照结果是 Java 读取同一批 MySQL 8.4 表的实测（e2e/nodejs/fixtures/codegen_mysql_meta.json，与 Go、Rust 共用）。
 *
 * PostgreSQL（编号 0 的主库，或 `jdbc:postgresql://` 的其它数据源）经 pg_catalog 读取当前 schema（current_schema()，外部数据源
 * 由 currentSchema 决定）的普通表与分区表，JDBC 类型名与 pgjdbc 42.7.14 getColumns 报告的一致（照 Go
 * internal/infra/codegen/meta.go 的 postgresJDBCType、postgresLength）。其它 JDBC 地址连不上（nodejs/AGENTS.md 第 13 节）。
 */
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

/** StrategyConfig#tableNameMatches：忽略大小写相等，或把配置的名字当 Java 正则全匹配；不是合法正则时按不匹配处理。 */
export function tableNameMatches(pattern: string, table: string): boolean {
  if (pattern.toLowerCase() === table.toLowerCase()) {
    return true;
  }
  try {
    return new RegExp(`^(?:${pattern})$`).test(table);
  } catch {
    return false;
  }
}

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

/** Java Comparator.comparing(TableInfo::getName)：String#compareTo 按 UTF-16 码元比较，与 JavaScript 的字符串比较相同。 */
export function sortByName<T extends { name: string }>(tables: T[]): T[] {
  return tables.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
}

/** 表结构读取的方言。 */
export type MetaDialect = 'mysql' | 'postgresql';

/** 一个数据源连接上的表结构读取（MySQL 或 PostgreSQL）。 */
export class MetaReader {
  constructor(
    private readonly query: MetaQuery,
    private readonly dialect: MetaDialect = 'mysql',
  ) {}

  /** 当前库的全部普通表，不排除任何表。 */
  async allTables(): Promise<DbTable[]> {
    const rows = await this.query(
      this.dialect === 'postgresql'
        ? "SELECT c.relname::text AS name, obj_description(c.oid, 'pg_class') AS comment " +
            'FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace ' +
            "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p')"
        : 'SELECT CAST(TABLE_NAME AS CHAR) AS name, CAST(TABLE_COMMENT AS CHAR) AS comment ' +
            "FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'",
      [],
    );
    return rows.map((row) => ({ name: text(row.name) ?? '', comment: formatComment(text(row.comment)) }));
  }

  /** DatabaseTableServiceImpl#getTableList0(id, null)：排除系统表后按表名排序（不读取字段）。 */
  async listTables(): Promise<DbTable[]> {
    const all = await this.allTables();
    return sortByName(all.filter((table) => !EXCLUDE_TABLES.some((pattern) => tableNameMatches(pattern, table.name))));
  }

  /** DatabaseTableServiceImpl#getTable：按名匹配（忽略大小写相等或正则全匹配）后排序取第一张，没有时为 null。 */
  async getTable(name: string): Promise<DbTableInfo | null> {
    const matched = sortByName((await this.allTables()).filter((table) => tableNameMatches(name, table.name)));
    const table = matched[0];
    if (table === undefined) {
      return null;
    }
    // Generator 以小写列名为键收集字段，忽略大小写重名时后一列覆盖前一列（位置不变）
    const fields: DbField[] = [];
    const columns = this.dialect === 'postgresql' ? await this.postgresFields(table.name) : await this.mysqlFields(table.name);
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
