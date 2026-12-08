/**
 * 表、字段定义的默认值，对应 Java CodegenBuilder。
 */
import { randomInt } from 'node:crypto';

import type { DbField, DbTableInfo } from './meta.js';
import { endsWithIgnoreCase, removeSuffixIgnoreCase, sanitizeComment, subAfter, subBefore, toCamelCase, upperFirst } from './naming.js';

/** 模板类型 CodegenTemplateTypeEnum。 */
export const TemplateType = {
  ONE: 1,
  TREE: 2,
  MASTER_NORMAL: 10,
  MASTER_ERP: 11,
  MASTER_INNER: 12,
  SUB: 15,
} as const;

export function isMasterTemplate(templateType: number): boolean {
  return (
    templateType === TemplateType.MASTER_NORMAL || templateType === TemplateType.MASTER_ERP || templateType === TemplateType.MASTER_INNER
  );
}

/** 生成场景 CodegenSceneEnum。 */
export const Scene = {
  ADMIN: 1,
  APP: 2,
} as const;

/** CodegenBuilder.BASE_DO_FIELDS：BaseDO 与租户的字段。 */
export const BASE_DO_FIELDS: ReadonlySet<string> = new Set(['createTime', 'updateTime', 'creator', 'updater', 'deleted', 'tenantId']);

/** buildTable 的结果：导入时再补上数据源、场景、前端类型与作者。 */
export interface BuiltTable {
  tableName: string;
  tableComment: string;
  moduleName: string;
  businessName: string;
  className: string;
  classComment: string;
  templateType: number;
}

/** buildColumns 的结果（不含编号与审计字段）。 */
export interface BuiltColumn {
  tableId: bigint;
  columnName: string;
  dataType: string;
  columnComment: string;
  nullable: boolean;
  primaryKey: boolean;
  ordinalPosition: number;
  javaType: string;
  javaField: string;
  example: string | null;
  createOperation: boolean;
  updateOperation: boolean;
  listOperation: boolean;
  listOperationCondition: string;
  listOperationResult: boolean;
  htmlType: string;
}

/**
 * CodegenBuilder#buildTable + initTableDefault：以 system_dict_type 为例，模块 system、业务 dicttype、类名 DictType；
 * 类描述去掉英文引号与末尾的「表」。
 */
export function buildTable(table: Pick<DbTableInfo, 'name' | 'comment'>): BuiltTable {
  const name = table.name.toLowerCase();
  const after = subAfter(name, '_');
  return {
    tableName: table.name,
    tableComment: table.comment,
    moduleName: subBefore(name, '_'),
    businessName: toCamelCase(after).toLowerCase(),
    className: upperFirst(toCamelCase(after)),
    classComment: removeSuffixIgnoreCase(sanitizeComment(table.comment), '表'),
    templateType: TemplateType.ONE,
  };
}

/** CodegenBuilder#buildColumns：排序从 1 开始，Byte 改为 Integer，dictType 从不推导（取列默认值 ''）。 */
export function buildColumns(tableId: bigint, fields: readonly DbField[]): BuiltColumn[] {
  return fields.map((field, index) => {
    const javaType = field.javaType === 'Byte' ? 'Integer' : field.javaType;
    const javaField = field.propertyName;
    const primaryKey = field.keyFlag;
    const inBase = BASE_DO_FIELDS.has(javaField);
    // CREATE_EXCLUDE = {id} ∪ BASE；UPDATE_EXCLUDE = BASE；LIST_EXCLUDE = {id} ∪ BASE − {createTime}；
    // LIST_RESULT_EXCLUDE = BASE − {createTime}
    const inListExclude = javaField === 'id' || (inBase && javaField !== 'createTime');
    let condition = '=';
    if (endsWithIgnoreCase(javaField, 'name')) {
      condition = 'LIKE';
    } else if (endsWithIgnoreCase(javaField, 'time') || endsWithIgnoreCase(javaField, 'date')) {
      condition = 'BETWEEN';
    }
    return {
      tableId,
      columnName: field.name,
      dataType: field.jdbcType,
      columnComment: sanitizeComment(field.comment),
      nullable: field.nullable,
      primaryKey,
      ordinalPosition: index + 1,
      javaType,
      javaField,
      example: example(javaField, field.name),
      createOperation: !(javaField === 'id' || inBase) && !primaryKey,
      updateOperation: !inBase || primaryKey,
      listOperation: !inListExclude && !primaryKey,
      listOperationCondition: condition,
      listOperationResult: !(inBase && javaField !== 'createTime'),
      htmlType: htmlTypeOf(javaField, javaType),
    };
  });
}

/** CodegenBuilder.COLUMN_HTML_TYPE_MAPPINGS：按属性名后缀（忽略大小写，后缀互不重叠）。 */
const HTML_TYPE_MAPPINGS: ReadonlyArray<readonly [string, string]> = [
  ['status', 'radio'],
  ['sex', 'radio'],
  ['type', 'select'],
  ['image', 'imageUpload'],
  ['file', 'fileUpload'],
  ['content', 'editor'],
  ['description', 'editor'],
  ['demo', 'editor'],
  ['time', 'datetime'],
  ['date', 'datetime'],
];

/** CodegenBuilder#processColumnUI：先按属性名后缀，Boolean 改为 radio，LocalDateTime 改为 datetime，兜底 input。 */
export function htmlTypeOf(javaField: string, javaType: string): string {
  if (javaType === 'Boolean') {
    return 'radio';
  }
  if (javaType === 'LocalDateTime') {
    return 'datetime';
  }
  return HTML_TYPE_MAPPINGS.find(([suffix]) => endsWithIgnoreCase(javaField, suffix))?.[1] ?? 'input';
}

function pick(...values: string[]): string {
  return values[randomInt(values.length)] ?? '';
}

/** CodegenBuilder#processColumnExample：按属性名、列名后缀给出随机示例值，都不满足时为 null。 */
export function example(javaField: string, columnName: string): string | null {
  const endsWith = (text: string, ...suffixes: string[]): boolean => suffixes.some((suffix) => endsWithIgnoreCase(text, suffix));
  if (endsWith(javaField, 'id', 'price', 'count')) {
    // hutool randomInt(1, Short.MAX_VALUE)：[1, 32767)
    return String(randomInt(1, 32767));
  }
  if (endsWith(javaField, 'name')) {
    return pick('张三', '李四', '王五', '赵六', '芋艿');
  }
  if (endsWith(javaField, 'status', 'type')) {
    return pick('1', '2');
  }
  if (endsWith(columnName, 'url')) {
    return 'https://www.iocoder.cn';
  }
  if (endsWith(columnName, 'reason')) {
    return pick('不喜欢', '不对', '不好', '不香');
  }
  if (endsWith(columnName, 'description', 'memo', 'remark')) {
    return pick('你猜', '随便', '你说的对');
  }
  return null;
}
