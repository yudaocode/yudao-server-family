/** CodegenTemplateTypeEnum：代码生成的模板类型。 */
export const CodegenTemplateType = {
  /** 单表（增删改查）。 */
  ONE: 1,
  /** 树表（增删改查）。 */
  TREE: 2,
  /** 主子表 - 主表 - 普通模式。 */
  MASTER_NORMAL: 10,
  /** 主子表 - 主表 - ERP 模式。 */
  MASTER_ERP: 11,
  /** 主子表 - 主表 - 内嵌模式。 */
  MASTER_INNER: 12,
  /** 主子表 - 子表。 */
  SUB: 15,
} as const;
