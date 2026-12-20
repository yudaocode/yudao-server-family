/** DbTypeEnum 中支持的数据库，取值为 TypeORM 数据源的 type。 */
export const DbType = {
  /** MySQL。 */
  MY_SQL: 'mysql',
  /** PostgreSQL。 */
  POSTGRE_SQL: 'postgres',
} as const;
