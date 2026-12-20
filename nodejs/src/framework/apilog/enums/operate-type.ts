/** OperateTypeEnum：操作日志的操作分类。 */
export const OperateType = {
  /** 其它。 */
  OTHER: 0,
  /** 查询。 */
  GET: 1,
  /** 新增。 */
  CREATE: 2,
  /** 修改。 */
  UPDATE: 3,
  /** 删除。 */
  DELETE: 4,
  /** 导出。 */
  EXPORT: 5,
  /** 导入。 */
  IMPORT: 6,
} as const;
