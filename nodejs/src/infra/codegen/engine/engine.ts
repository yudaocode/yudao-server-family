/**
 * 代码生成引擎，对应 Java CodegenEngine（Velocity 模板）。模板改写成 TypeScript 函数（templates-*.ts），逐行输出 Velocity
 * 2 按行吞掉控制指令（space gobbling lines）之后的文本。
 *
 * 首版只支持 Vue3 Element Plus（frontType 20）与单表（ONE）、子表单独生成（SUB）两种模板类型；Java 配置固定为
 * deleteBatchEnable=true、importEnable=false、unitTestEnable=false、voType=VO（yudao-server 的 application.yaml），
 * 模板按这组取值展开。后端生成本仓库 NestJS 风格的 TypeScript 代码代替 Java 代码；sql/sql.sql 与三个 Vue 文件与 Java
 * 逐字节一致（testdata 对照 Java 实跑，与 Go 共用同一份夹具与基准）。
 */
import { CodegenFrontType } from '../../enums/codegen-front-type.js';
import { CodegenScene } from '../../enums/codegen-scene.js';
import { CodegenTemplateType } from '../../enums/codegen-template-type.js';
import { countOf, equalsIgnoreCase, lowerFirst, removeLineContains, removePrefix, toSymbolCase, toUnderlineCase, upperFirst } from '../meta/naming.js';
import { nodeFiles } from '../templates/templates-node.js';
import { sqlTemplate } from '../templates/templates-sql.js';
import { apiTemplate, formTemplate, indexTemplate } from '../templates/templates-vue3.js';

/** 首版不支持的前端类型或模板类型，按「功能未实现」返回。 */
export class UnsupportedTemplateError extends Error {
  constructor() {
    super('代码生成首版只支持 Vue3 Element Plus 的单表与子表模板');
  }
}

/** 生成用到的表定义字段（CodegenTableDO 的子集）。 */
export interface GenTableInput {
  tableName: string;
  moduleName: string;
  businessName: string;
  className: string;
  classComment: string;
  scene: number;
  templateType: number;
  frontType: number;
  parentMenuId: bigint | null;
}

/** 生成用到的字段定义（CodegenColumnDO 的子集）。 */
export interface GenColumnInput {
  columnName: string;
  columnComment: string;
  javaType: string;
  javaField: string;
  dictType: string | null;
  htmlType: string;
  listOperationCondition: string;
  primaryKey: boolean;
  nullable: boolean;
  createOperation: boolean;
  updateOperation: boolean;
  listOperation: boolean;
  listOperationResult: boolean;
}

/** 生成的一个文件；按 Java 的生成顺序排列。 */
export interface GenFile {
  path: string;
  code: string;
}

/** 字段与模板里由 CodegenHelper 计算的派生值。 */
export interface GenColumn {
  readonly columnName: string;
  readonly columnComment: string;
  readonly javaType: string;
  readonly javaField: string;
  /** null 按 ''（模板里 `!= ""` 判断）。 */
  readonly dictType: string;
  readonly htmlType: string;
  readonly listOperationCondition: string;
  readonly primaryKey: boolean;
  readonly nullable: boolean;
  readonly createOperation: boolean;
  readonly updateOperation: boolean;
  readonly listOperation: boolean;
  readonly listOperationResult: boolean;
  readonly isCollection: boolean;
  readonly isLongCollection: boolean;
  readonly isCollectionFormColumn: boolean;
  readonly collectionTsType: string;
  readonly dictMethod: string;
  readonly dictTypeUpper: string;
  readonly javaTypeLower: string;
  readonly optionalInTs: boolean;
}

export interface GenFunction {
  readonly name: string;
  readonly op: string;
  readonly count: number;
}

/** 模板上下文，对应 Java CodegenEngine#initBindingMap 用到的变量。 */
export interface GenContext {
  readonly table: GenTableInput;
  readonly columns: readonly GenColumn[];
  readonly primaryColumn: GenColumn | null;
  readonly simpleClassName: string;
  readonly simpleClassNameUnderlineCase: string;
  readonly classNameVar: string;
  readonly simpleClassNameStrikeCase: string;
  readonly permissionPrefix: string;
  readonly baseUrl: string;
  readonly dbType: string;
  /** sql 里的 `${table.parentMenuId}`：为 null 时 Velocity 原样输出引用文本。 */
  readonly parentMenuId: string;
  readonly functions: readonly GenFunction[];
}

function genColumn(column: GenColumnInput): GenColumn {
  const { javaType, htmlType } = column;
  // CodegenHelper#isCollection、isLongCollection、getCollectionTsType
  const isCollection = htmlType === 'checkbox' && (javaType === 'String' || javaType === 'Integer' || javaType === 'Long');
  const isLongCollection = isCollection && javaType === 'Long';
  const collectionTsType = javaType === 'String' ? 'string[]' : isLongCollection ? '(number | string)[]' : 'number[]';
  // 模板里计算 $dictMethod 的分支
  let dictMethod = 'getDictOptions';
  if (isLongCollection) {
    dictMethod = 'getStrDictOptions';
  } else if (javaType === 'Integer' || javaType === 'Long' || javaType === 'Byte' || javaType === 'Short') {
    dictMethod = 'getIntDictOptions';
  } else if (javaType === 'String') {
    dictMethod = 'getStrDictOptions';
  } else if (javaType === 'Boolean') {
    dictMethod = 'getBoolDictOptions';
  }
  const dictType = column.dictType ?? '';
  return {
    columnName: column.columnName,
    columnComment: column.columnComment,
    javaType,
    javaField: column.javaField,
    dictType,
    htmlType,
    listOperationCondition: column.listOperationCondition,
    primaryKey: column.primaryKey,
    nullable: column.nullable,
    createOperation: column.createOperation,
    updateOperation: column.updateOperation,
    listOperation: column.listOperation,
    listOperationResult: column.listOperationResult,
    isCollection,
    isLongCollection,
    isCollectionFormColumn: isCollection && (column.createOperation || column.updateOperation),
    collectionTsType,
    dictMethod,
    dictTypeUpper: dictType.toUpperCase(),
    javaTypeLower: javaType.toLowerCase(),
    optionalInTs: column.updateOperation && !column.primaryKey && !column.nullable,
  };
}

/**
 * Vue 模板对列表查询、列表展示与表单字段计算 `$javaField.substring(0,1)`，字段名为空串时 Java 抛
 * StringIndexOutOfBoundsException（Velocity MethodInvocationException），整次生成失败。
 */
function usesAttrName(column: GenColumn): boolean {
  return column.listOperation || column.listOperationResult || column.createOperation || column.updateOperation;
}

/** 规范化类名：去掉模块名前缀（TestDictType → DictType），类名与模块名相同时保留。 */
export function simpleClassNameOf(className: string, moduleName: string): string {
  return equalsIgnoreCase(className, moduleName) ? className : removePrefix(className, upperFirst(moduleName));
}

const FUNCTIONS: readonly GenFunction[] = [
  { name: '查询', op: 'query', count: 1 },
  { name: '创建', op: 'create', count: 2 },
  { name: '更新', op: 'update', count: 3 },
  { name: '删除', op: 'delete', count: 4 },
  // sql.vm：importEnable=false 时没有「导入」按钮
  { name: '导出', op: 'export', count: 5 },
];

/** CodegenEngine#initBindingMap（单表、子表单独生成）。 */
export function genContext(dbType: string, table: GenTableInput, columns: readonly GenColumnInput[]): GenContext {
  const genColumns = columns.map((column) => {
    const built = genColumn(column);
    if (built.javaField === '' && usesAttrName(built)) {
      throw new Error(`字段 ${column.columnName} 的 Java 属性名为空，无法生成代码`);
    }
    return built;
  });
  const simpleClassName = simpleClassNameOf(table.className, table.moduleName);
  const strikeCase = toSymbolCase(simpleClassName, '-');
  return {
    table,
    columns: genColumns,
    primaryColumn: genColumns.find((column) => column.primaryKey) ?? null,
    simpleClassName,
    simpleClassNameUnderlineCase: toUnderlineCase(simpleClassName),
    classNameVar: lowerFirst(simpleClassName),
    simpleClassNameStrikeCase: strikeCase,
    permissionPrefix: `${table.moduleName}:${strikeCase}`,
    baseUrl: `/${table.moduleName}/${strikeCase}`,
    dbType,
    parentMenuId: table.parentMenuId === null ? '${table.parentMenuId}' : table.parentMenuId.toString(),
    functions: FUNCTIONS,
  };
}

/** 首版支持的组合：Vue3 Element Plus，单表或子表单独生成。 */
export function supportsTemplate(table: Pick<GenTableInput, 'frontType' | 'templateType'>): boolean {
  return (
    table.frontType === CodegenFrontType.VUE3_ELEMENT_PLUS &&
    (table.templateType === CodegenTemplateType.ONE || table.templateType === CodegenTemplateType.SUB)
  );
}

/** CodegenEngine#vue3FilePath：`yudao-ui-${sceneEnum.basePackage}-vue3/src/`（admin 或 app）。 */
function vue3Root(ctx: GenContext): string {
  return ctx.table.scene === CodegenScene.APP ? 'yudao-ui-app-vue3/src/' : 'yudao-ui-admin-vue3/src/';
}

/** 一个 Vue 或 SQL 模板：Java 的模板路径（prettyCode 按它判断）、输出路径与内容。 */
interface VmTemplate {
  readonly vmPath: string;
  path(ctx: GenContext): string;
  render(ctx: GenContext): string;
}

const SQL_TEMPLATE: VmTemplate = { vmPath: 'codegen/sql/sql.vm', path: () => 'sql/sql.sql', render: sqlTemplate };

const VUE3_TEMPLATES: readonly VmTemplate[] = [
  {
    vmPath: 'codegen/vue3/views/index.vue.vm',
    path: (ctx) => `${vue3Root(ctx)}views/${ctx.table.moduleName}/${ctx.table.businessName}/index.vue`,
    render: indexTemplate,
  },
  {
    vmPath: 'codegen/vue3/views/form.vue.vm',
    path: (ctx) => `${vue3Root(ctx)}views/${ctx.table.moduleName}/${ctx.table.businessName}/${ctx.simpleClassName}Form.vue`,
    render: formTemplate,
  },
  {
    vmPath: 'codegen/vue3/api/api.ts.vm',
    path: (ctx) => `${vue3Root(ctx)}api/${ctx.table.moduleName}/${ctx.table.businessName}/index.ts`,
    render: apiTemplate,
  },
];

/** CodegenEngine#execute：先后端（TypeScript 代替 Java）与 sql/sql.sql，再前端。 */
export function execute(dbType: string, table: GenTableInput, columns: readonly GenColumnInput[]): GenFile[] {
  if (!supportsTemplate(table)) {
    throw new UnsupportedTemplateError();
  }
  const ctx = genContext(dbType, table, columns);
  const files: GenFile[] = [
    ...nodeFiles(ctx),
    ...[SQL_TEMPLATE, ...VUE3_TEMPLATES].map((template) => ({
      path: template.path(ctx),
      code: prettyCode(template.render(ctx), template.vmPath),
    })),
  ];
  // CodegenEngine#registerGeneratedSource：路径重复时报错
  const seen = new Set<string>();
  for (const file of files) {
    if (seen.has(file.path)) {
      throw new Error(`生成文件路径重复：${file.path}`);
    }
    seen.add(file.path);
  }
  return files;
}

/** CodegenEngine#prettyCode：去掉 Vue 里多余的逗号与未使用的导入。 */
export function prettyCode(source: string, vmPath: string): string {
  let content = source;
  if (!vmPath.includes('vben5') && !vmPath.includes('vue3_admin_uniapp')) {
    content = content.replace(/,\r?\n}/g, '\n}').replace(/,\r?\n {2}}/g, '\n  }');
  }
  if (countOf(content, 'dateFormatter') === 1) {
    content = removeLineContains(content, 'dateFormatter');
  }
  if (countOf(content, 'this.refs') >= 1) {
    content = content.replaceAll('this.refs', 'this.$refs');
  }
  for (const name of ['getIntDictOptions', 'getStrDictOptions', 'getBoolDictOptions']) {
    if (countOf(content, name) === 1) {
      content = content.replaceAll(`${name}, `, '');
    }
  }
  if (countOf(content, 'DICT_TYPE.') === 0) {
    content = removeLineContains(content, 'DICT_TYPE');
  }
  if (vmPath.includes('vue3_admin_uniapp')) {
    content = content.replace(/^[\t ]+$/gm, '');
    if (!content.endsWith('\n')) {
      content += '\n';
    }
  }
  return content;
}
