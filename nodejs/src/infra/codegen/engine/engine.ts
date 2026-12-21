/**
 * 代码生成引擎，对应 Java CodegenEngine（Velocity 模板）。模板改写成 TypeScript 函数（templates-*.ts），逐行输出 Velocity
 * 2 按行吞掉控制指令（space gobbling lines）之后的文本。
 *
 * 支持 Vue3 Element Plus（20）与 Vben2（30）；模板类型支持单表（ONE）、树表（TREE）、主子表的三种主表（MASTER_NORMAL、
 * MASTER_ERP、MASTER_INNER）与子表单独生成（SUB）；其它前端类型按「功能未实现」返回（家族范围，同 Go）。Java 配置固定为
 * deleteBatchEnable=true、importEnable=false、unitTestEnable=false、voType=VO（yudao-server 的 application.yaml），
 * 模板按这组取值展开。后端生成本仓库 NestJS 风格的 TypeScript 代码代替 Java 代码；sql/sql.sql 与 Vue 文件与 Java
 * 逐字节一致（单表、子表的夹具与 Go 共用，对照 Java 实跑；主子表的夹具与基准取自 PHP 端，同样是 Java 实跑的 SHA-256）。
 */
import { CodegenFrontType } from '../../enums/codegen-front-type.js';
import { CodegenScene } from '../../enums/codegen-scene.js';
import { CodegenTemplateType } from '../../enums/codegen-template-type.js';
import { countOf, equalsIgnoreCase, lowerFirst, removeLineContains, removePrefix, toSymbolCase, toUnderlineCase, upperFirst } from '../meta/naming.js';
import { nodeFiles } from '../templates/templates-node.js';
import { sqlTemplate } from '../templates/templates-sql.js';
import * as vben2 from '../templates/templates-vben2.js';
import { apiTemplate, formTemplate, indexTemplate } from '../templates/templates-vue3.js';
import { formSubErpTemplate, formSubNormalTemplate, listSubTemplate } from '../templates/templates-vue3-sub.js';

/** 不支持的前端类型或模板类型，按「功能未实现」返回。 */
export class UnsupportedTemplateError extends Error {
  constructor() {
    super('暂不支持该前端类型或模板类型');
  }
}

/** 数据库编号：运行时是 bigint，夹具里是数字。 */
export type GenId = bigint | number;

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
  /** 子表：与主表关联的字段编号（subJoinColumnId）。 */
  subJoinColumnId?: GenId | null;
  /** 子表：是否一对多（subJoinMany，null 按 false）。 */
  subJoinMany?: boolean | null;
  /** 树表：父编号字段、名字字段的编号（treeParentColumnId、treeNameColumnId）。 */
  treeParentColumnId?: GenId | null;
  treeNameColumnId?: GenId | null;
}

/** 主子表的一张子表：表定义与字段（对应 execute 的 subTables、subColumnsList 的一组）。 */
export interface GenSubInput {
  table: GenTableInput;
  columns: readonly GenColumnInput[];
}

/** 生成用到的字段定义（CodegenColumnDO 的子集）。 */
export interface GenColumnInput {
  /** 字段编号：树表的父、名字字段与子表的关联字段按它认定。 */
  id?: GenId | null;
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
  /** 字段编号的文本（模板里 `$column.id == $subJoinColumn.id` 按值比较）；没有编号为 null。 */
  readonly id: string | null;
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

/**
 * 主子表的一张子表，对应 initBindingMap 的 subTables、subColumnsList、subPrimaryColumns、subJoinColumns、
 * subJoinColumn_strikeCases、subSimpleClassNames、subClassNameVars、simpleClassNameUnderlineCases、
 * subSimpleClassName_strikeCases 的同一个下标。
 */
export interface GenSub {
  readonly table: GenTableInput;
  readonly columns: readonly GenColumn[];
  readonly primaryColumn: GenColumn | null;
  /** 关联字段（subJoinColumns）。 */
  readonly joinColumn: GenColumn;
  /** 关联字段的 strike case（subJoinColumn_strikeCases）。 */
  readonly joinStrikeCase: string;
  /** 关联字段首字母大写（模板里的 SubJoinColumnName）。 */
  readonly joinName: string;
  /** 是否一对多（subJoinMany，null 按 false）。 */
  readonly many: boolean;
  /** 子表规范化类名：只去掉模块名前缀（subSimpleClassNames）。 */
  readonly simpleClassName: string;
  readonly classNameVar: string;
  readonly simpleClassNameUnderlineCase: string;
  readonly simpleClassNameStrikeCase: string;
  /** 主表 SaveReqVO、TS 接口里的子表属性名：一对多时加 s。 */
  readonly fieldName: string;
}

/** 模板上下文，对应 Java CodegenEngine#initBindingMap 用到的变量。 */
export interface GenContext {
  readonly table: GenTableInput;
  readonly columns: readonly GenColumn[];
  readonly primaryColumn: GenColumn | null;
  /** 树表：父编号字段（treeParentColumn），其它模板类型为 null。 */
  readonly treeParentColumn: GenColumn | null;
  /** 树表：名字字段（treeNameColumn），其它模板类型为 null。 */
  readonly treeNameColumn: GenColumn | null;
  /** 主子表的各子表（subTables 为空时是空数组）。 */
  readonly subs: readonly GenSub[];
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
    id: column.id === undefined || column.id === null ? null : column.id.toString(),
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

/**
 * 子表字段：表单组件（form_sub_*）对新增、修改字段计算 `$javaField.substring(0,1)`，MASTER_ERP、MASTER_INNER 的列表组件
 * （list_sub_*）对列表展示字段计算；MASTER_NORMAL 没有子表的列表组件。
 */
function usesSubAttrName(column: GenColumn, masterTemplateType: number): boolean {
  return (
    column.createOperation || column.updateOperation || (column.listOperationResult && masterTemplateType !== CodegenTemplateType.MASTER_NORMAL)
  );
}

function sameId(a: string | null, b: GenId | null | undefined): boolean {
  return a !== null && b !== null && b !== undefined && a === b.toString();
}

/**
 * initBindingMap 里一张子表的派生值：关联字段按 subJoinColumnId 找（找不到时 Java 空指针，整次生成失败），api.ts 与
 * 子表组件对它计算 `javaField.substring(0,1)`，属性名为空时 Java 抛 StringIndexOutOfBoundsException。
 */
function genSub(sub: GenSubInput, masterTemplateType: number): GenSub {
  const { table } = sub;
  const columns = sub.columns.map((column) => {
    const built = genColumn(column);
    if (built.javaField === '' && usesSubAttrName(built, masterTemplateType)) {
      throw new Error(`字段 ${column.columnName} 的 Java 属性名为空，无法生成代码`);
    }
    return built;
  });
  const joinColumn = columns.find((column) => sameId(column.id, table.subJoinColumnId));
  if (joinColumn === undefined) {
    throw new Error(`子表 ${table.tableName} 的关联字段不存在，无法生成代码`);
  }
  if (joinColumn.javaField === '') {
    throw new Error(`子表 ${table.tableName} 的关联字段的 Java 属性名为空，无法生成代码`);
  }
  const simpleClassName = removePrefix(table.className, upperFirst(table.moduleName));
  const many = table.subJoinMany === true;
  const classNameVar = lowerFirst(simpleClassName);
  return {
    table,
    columns,
    primaryColumn: columns.find((column) => column.primaryKey) ?? null,
    joinColumn,
    joinStrikeCase: toSymbolCase(joinColumn.javaField, '-'),
    joinName: upperFirst(joinColumn.javaField),
    many,
    simpleClassName,
    classNameVar,
    simpleClassNameUnderlineCase: toUnderlineCase(simpleClassName),
    simpleClassNameStrikeCase: toSymbolCase(simpleClassName, '-'),
    fieldName: classNameVar + (many ? 's' : ''),
  };
}

/** CodegenEngine#initBindingMap（单表、树表、子表单独生成与主子表）。 */
export function genContext(
  dbType: string,
  table: GenTableInput,
  columns: readonly GenColumnInput[],
  subTables: readonly GenSubInput[] = [],
): GenContext {
  const genColumns = columns.map((column) => {
    const built = genColumn(column);
    if (built.javaField === '' && usesAttrName(built)) {
      throw new Error(`字段 ${column.columnName} 的 Java 属性名为空，无法生成代码`);
    }
    return built;
  });
  const simpleClassName = simpleClassNameOf(table.className, table.moduleName);
  const strikeCase = toSymbolCase(simpleClassName, '-');
  // 特殊：树表专属逻辑，父、名字字段找不到时 Java 空指针（treeParentColumn.getJavaField()）
  let treeParentColumn: GenColumn | null = null;
  let treeNameColumn: GenColumn | null = null;
  if (table.templateType === CodegenTemplateType.TREE) {
    treeParentColumn = genColumns.find((column) => sameId(column.id, table.treeParentColumnId)) ?? null;
    treeNameColumn = genColumns.find((column) => sameId(column.id, table.treeNameColumnId)) ?? null;
    if (treeParentColumn === null) {
      throw new Error(`树表 ${table.tableName} 的父编号字段不存在，无法生成代码`);
    }
    if (treeNameColumn === null) {
      throw new Error(`树表 ${table.tableName} 的名字字段不存在，无法生成代码`);
    }
  }
  return {
    table,
    columns: genColumns,
    primaryColumn: genColumns.find((column) => column.primaryKey) ?? null,
    treeParentColumn,
    treeNameColumn,
    subs: subTables.map((sub) => genSub(sub, table.templateType)),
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

/** 支持的组合：Vue3 Element Plus、Vben2，单表、树表、子表单独生成与主子表的三种主表。 */
export function supportsTemplate(table: Pick<GenTableInput, 'frontType' | 'templateType'>): boolean {
  return (
    (table.frontType === CodegenFrontType.VUE3_ELEMENT_PLUS || table.frontType === CodegenFrontType.VUE3_VBEN2_ANTD_SCHEMA) &&
    (
      [
        CodegenTemplateType.ONE,
        CodegenTemplateType.TREE,
        CodegenTemplateType.MASTER_NORMAL,
        CodegenTemplateType.MASTER_ERP,
        CodegenTemplateType.MASTER_INNER,
        CodegenTemplateType.SUB,
      ] as readonly number[]
    ).includes(table.templateType)
  );
}

/** CodegenEngine#vue3FilePath：`yudao-ui-${sceneEnum.basePackage}-{vue3|vben}/src/`（admin 或 app）。 */
function vue3Root(ctx: GenContext): string {
  const scene = ctx.table.scene === CodegenScene.APP ? 'app' : 'admin';
  const ui = ctx.table.frontType === CodegenFrontType.VUE3_VBEN2_ANTD_SCHEMA ? 'vben' : 'vue3';
  return `yudao-ui-${scene}-${ui}/src/`;
}

/** 一个 Vue 或 SQL 模板：Java 的模板路径（prettyCode 按它判断）、输出路径与内容。 */
interface VmTemplate {
  readonly vmPath: string;
  path(ctx: GenContext): string;
  render(ctx: GenContext): string;
}

const SQL_TEMPLATE: VmTemplate = { vmPath: 'codegen/sql/sql.vm', path: () => 'sql/sql.sql', render: sqlTemplate };

const VUE3_INDEX_TEMPLATES: readonly VmTemplate[] = [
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
];

const VUE3_API_TEMPLATE: VmTemplate = {
  vmPath: 'codegen/vue3/api/api.ts.vm',
  path: (ctx) => `${vue3Root(ctx)}api/${ctx.table.moduleName}/${ctx.table.businessName}/index.ts`,
  render: apiTemplate,
};

/** 主子表的子表组件模板（generateSubCode：逐个子表生成，模板按主表的模板类型过滤）。 */
interface SubVmTemplate {
  readonly vmPath: string;
  readonly suffix: string;
  /** 主表的哪些模板类型生成这个模板。 */
  readonly types: readonly number[];
  render(ctx: GenContext, sub: GenSub): string;
}

/** FRONT_TEMPLATES 里 VUE3_ELEMENT_PLUS 的顺序：form_sub_normal、form_sub_inner、form_sub_erp、list_sub_inner、list_sub_erp。 */
const VUE3_SUB_TEMPLATES: readonly SubVmTemplate[] = [
  {
    vmPath: 'codegen/vue3/views/components/form_sub_normal.vue.vm',
    suffix: 'Form.vue',
    types: [CodegenTemplateType.MASTER_NORMAL],
    render: formSubNormalTemplate,
  },
  {
    // form_sub_inner.vue.vm 只有 `#parse` form_sub_normal：与普通模式相同的表单
    vmPath: 'codegen/vue3/views/components/form_sub_inner.vue.vm',
    suffix: 'Form.vue',
    types: [CodegenTemplateType.MASTER_INNER],
    render: formSubNormalTemplate,
  },
  {
    vmPath: 'codegen/vue3/views/components/form_sub_erp.vue.vm',
    suffix: 'Form.vue',
    types: [CodegenTemplateType.MASTER_ERP],
    render: formSubErpTemplate,
  },
  {
    // list_sub_inner.vue.vm 只有 `#parse` list_sub_erp：模板里按 templateType 区分分页与增删改
    vmPath: 'codegen/vue3/views/components/list_sub_inner.vue.vm',
    suffix: 'List.vue',
    types: [CodegenTemplateType.MASTER_INNER],
    render: listSubTemplate,
  },
  {
    vmPath: 'codegen/vue3/views/components/list_sub_erp.vue.vm',
    suffix: 'List.vue',
    types: [CodegenTemplateType.MASTER_ERP],
    render: listSubTemplate,
  },
];

function frontendFiles(ctx: GenContext): GenFile[] {
  const { table } = ctx;
  const views = `${vue3Root(ctx)}views/${table.moduleName}/${table.businessName}/`;
  if (table.frontType === CodegenFrontType.VUE3_VBEN2_ANTD_SCHEMA) {
    const api = `${vue3Root(ctx)}api/${table.moduleName}/${table.businessName}/index.ts`;
    return [
      { path: `${views}${ctx.classNameVar}.data.ts`, code: prettyCode(vben2.dataTemplate(ctx), 'codegen/vue3_vben/views/data.ts.vm') },
      { path: `${views}index.vue`, code: prettyCode(vben2.indexTemplate(ctx), 'codegen/vue3_vben/views/index.vue.vm') },
      { path: `${views}${ctx.simpleClassName}Modal.vue`, code: prettyCode(vben2.formTemplate(ctx), 'codegen/vue3_vben/views/form.vue.vm') },
      { path: api, code: prettyCode(vben2.apiTemplate(ctx), 'codegen/vue3_vben/api/api.ts.vm') },
    ];
  }
  const render = (template: VmTemplate): GenFile => ({ path: template.path(ctx), code: prettyCode(template.render(ctx), template.vmPath) });
  return [
    ...VUE3_INDEX_TEMPLATES.map(render),
    // 特殊：主子表专属逻辑（没有子表时不生成）
    ...VUE3_SUB_TEMPLATES.filter((template) => template.types.includes(table.templateType)).flatMap((template) =>
      ctx.subs.map((sub) => ({
        path: `${views}components/${sub.simpleClassName}${template.suffix}`,
        code: prettyCode(template.render(ctx, sub), template.vmPath),
      })),
    ),
    render(VUE3_API_TEMPLATE),
  ];
}

/**
 * CodegenEngine#execute：先后端（TypeScript 代替 Java）与 sql/sql.sql，再前端。
 *
 * @param subTables 子表及其字段，当且仅当主子表时使用（Java 的 subTables、subColumnsList）
 */
export function execute(dbType: string, table: GenTableInput, columns: readonly GenColumnInput[], subTables: readonly GenSubInput[] = []): GenFile[] {
  if (!supportsTemplate(table)) {
    throw new UnsupportedTemplateError();
  }
  const ctx = genContext(dbType, table, columns, subTables);
  const sql = { path: SQL_TEMPLATE.path(ctx), code: prettyCode(SQL_TEMPLATE.render(ctx), SQL_TEMPLATE.vmPath) };
  const files: GenFile[] = [...nodeFiles(ctx), sql, ...frontendFiles(ctx)];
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
