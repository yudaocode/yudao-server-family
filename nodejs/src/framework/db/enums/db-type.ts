/** DbTypeEnum 中支持的数据库，取值为 TypeORM 数据源的 type。 */
export const DbType = {
  /** MySQL。 */
  MY_SQL: 'mysql',
  /** MariaDB 共享读使用 LOCK IN SHARE MODE。 */
  MARIA_DB: 'mariadb',
  /** PostgreSQL。 */
  POSTGRE_SQL: 'postgres',
  /** SQL Server。 */
  SQL_SERVER: 'mssql',
} as const;
