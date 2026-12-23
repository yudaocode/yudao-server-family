/**
 * 生成本仓库风格的 NestJS 后端代码，代替 Java 的 DO、VO、Mapper、Service、Controller 模板（同 Go 生成 Go 代码）：
 * repository（表访问）、service、dto、controller、module 与错误码，放在 `nodejs/src/{模块}/{业务}/`。
 *
 * 类型对应：Long → bigint；Integer、Short、Byte → number；String 与其它未知类型 → string；Boolean → boolean（库里
 * bit(1)）；LocalDateTime、Date → Date（库里 datetime，按服务端时区换算，响应为毫秒时间戳）；LocalDate（库里 DATE）→
 * framework/common/util/date 的 LocalDate（只有年月日，不经时区，响应为 [年, 月, 日]，请求按 jsr310 LocalDateDeserializer，范围查询
 * 按 `LocalDate[]` 绑定）；BigDecimal、Double、Float → 库里读出的数字原文（string），响应转成 number；多选字段
 * （CodegenHelper#isCollection）→ 数组（库里存 JSON 数组文本）。表按 BaseDO 与租户生成（creator、create_time、updater、
 * update_time、deleted、tenant_id，按物理列认定，列配置里改了 Java 属性名也照样由框架读写），主键一律按 Long。
 */
import { CodegenScene } from '../../enums/codegen-scene.js';
import { CodegenTemplateType } from '../../enums/codegen-template-type.js';
import type { GenColumn, GenContext, GenFile, GenSub } from '../engine/engine.js';
import { lowerFirst, toUnderlineCase, upperFirst } from '../meta/naming.js';

type Kind = 'long' | 'int' | 'string' | 'bool' | 'time' | 'date' | 'decimal';

function kindOf(javaType: string): Kind {
  switch (javaType) {
    case 'Long':
      return 'long';
    case 'Integer':
    case 'Short':
    case 'Byte':
      return 'int';
    case 'Boolean':
      return 'bool';
    case 'LocalDateTime':
    case 'Date':
      return 'time';
    case 'LocalDate':
      return 'date';
    case 'BigDecimal':
    case 'Double':
    case 'Float':
      return 'decimal';
    default:
      return 'string';
  }
}

const IDENTIFIER = /^[A-Za-z_$][A-Za-z0-9_$]*$/;

/** TypeScript 单引号字符串字面量。 */
function str(text: string): string {
  return `'${text
    .replaceAll('\\', '\\\\')
    .replaceAll("'", "\\'")
    .replaceAll('\n', '\\n')
    .replaceAll('\r', '\\r')
    .replaceAll('\u2028', '\\u2028')
    .replaceAll('\u2029', '\\u2029')}'`;
}

/** 单行注释的文案：换行换成空格，避免提前结束块注释。 */
function comment(text: string): string {
  return text.replace(/\r\n|\r|\n|\u2028|\u2029/g, ' ').replaceAll('*/', '*\\/');
}

/** 属性名：合法标识符原样，否则写成字符串字面量。 */
function key(name: string): string {
  return IDENTIFIER.test(name) ? name : str(name);
}

/** 取属性：`obj.name` 或 `obj['name']`。 */
function member(object: string, name: string): string {
  return IDENTIFIER.test(name) ? `${object}.${name}` : `${object}[${str(name)}]`;
}

/**
 * 生成物里引用列的表达式：运行时按连接的方言加引号（framework/db/dialect.ts 的 qualifiedColumn，MySQL 反引号、PostgreSQL
 * 双引号），列名可以是保留字或带特殊字符。生成物里的 `manager` 是当前的 EntityManager。
 */
function sqlColumn(column: string): string {
  return `qualifiedColumn(manager, 't', ${str(column)})`;
}

/** 类型名：规范化类名去掉非标识符字符，首字符不是字母时加 X 前缀。 */
function typeName(simpleClassName: string): string {
  const cleaned = simpleClassName.replace(/[^A-Za-z0-9_$]/g, '_');
  return /^[A-Za-z]/.test(cleaned) ? upperFirst(cleaned) : `X${cleaned}`;
}

interface NodeColumn {
  readonly column: GenColumn;
  readonly kind: Kind;
  readonly collection: boolean;
  /** 主键或 BaseDO 字段：模型里是固定属性。 */
  readonly fixed: boolean;
}

/** 模型（repository 的行类型）里的属性类型。 */
function modelType(c: NodeColumn): string {
  if (c.collection) {
    return { long: 'bigint[]', int: 'number[]' }[c.kind as 'long' | 'int'] ?? 'Array<string | null>';
  }
  return { long: 'bigint', int: 'number', string: 'string', bool: 'boolean', time: 'Date', date: 'LocalDate', decimal: 'string' }[c.kind];
}

/** 库里读出的值转成模型属性。 */
function fromRow(c: NodeColumn): string {
  const value = member('row', c.column.columnName);
  if (c.collection) {
    return `${{ long: 'toLongListOrNull', int: 'toIntListOrNull' }[c.kind as 'long' | 'int'] ?? 'toStringListOrNull'}(${value})`;
  }
  switch (c.kind) {
    case 'long':
      return `toBigIntOrNull(${value})`;
    case 'int':
      return `nullableOf(${value}, toInt)`;
    case 'bool':
      return `nullableOf(${value}, bitToBoolean)`;
    case 'time':
      return `nullableOf(${value}, (value) => clock.parse(String(value)))`;
    case 'date':
      // 数据源开了 dateStrings，DATE 读出 `yyyy-MM-dd` 原文
      return `nullableOf(${value}, toLocalDate)`;
    default:
      return `toStringOrNull(${value})`;
  }
}

/** 请求 DTO 的字段类型（json-decode 的 FieldKind）与 TypeScript 类型。 */
function dtoField(c: NodeColumn): { kind: string; type: string } {
  if (c.collection) {
    return c.kind === 'string' ? { kind: 'stringList', type: 'Array<string | null>' } : { kind: 'longSet', type: 'Array<bigint | null>' };
  }
  switch (c.kind) {
    case 'long':
      return { kind: 'long', type: 'bigint' };
    case 'int':
      return { kind: 'integer', type: 'number' };
    case 'bool':
      return { kind: 'boolean', type: 'boolean' };
    case 'time':
      return { kind: 'dateTime', type: 'DateTimeInput' };
    case 'date':
      return { kind: 'localDate', type: 'LocalDate' };
    default:
      // BigDecimal、Double、Float 按数字原文绑定
      return { kind: 'string', type: 'string' };
  }
}

/** 请求字段写入库的值。 */
function toColumnValue(c: NodeColumn, object = 'req'): string {
  const value = member(object, c.column.javaField);
  if (c.collection) {
    return `jsonArrayText(${value})`;
  }
  switch (c.kind) {
    case 'bool':
      return `${value} === null ? null : Number(${value})`;
    case 'time':
      return `${value} === null ? null : localDateTimeText(${value}, this.clock)`;
    case 'date':
      return `${value} === null ? null : ${value}.toString()`;
    default:
      return value;
  }
}

/** 响应字段的类型与取值：固定列按物理列取模型里的固定属性（属性名见 {@link Names#fixed}）。 */
function respField(c: NodeColumn, primary: boolean, n: Names): { type: string; value: string } {
  if (primary) {
    return { type: 'bigint', value: member('row', n.fixed.id) };
  }
  const base = c.fixed ? BASE_COLUMNS.get(c.column.columnName.toLowerCase()) : undefined;
  if (base !== undefined) {
    return { type: base.type, value: member('row', n.fixed[base.property]) };
  }
  const value = member('row', c.column.javaField);
  if (c.kind === 'decimal' && !c.collection) {
    return { type: 'number | null', value: `${value} === null ? null : Number(${value})` };
  }
  return { type: `${modelType(c)} | null`, value };
}

/** 接口文档里响应字段的结构（OpenAPI SchemaObject 的源码），与 {@link respField} 的类型对应。 */
function respSchema(c: NodeColumn, primary: boolean, n: Names): string {
  const { type } = respField(c, primary, n);
  const base = type.replace(/ \| null$/, '');
  const parts =
    {
      bigint: ['...LONG_SCHEMA'],
      number: [`type: '${c.kind === 'int' ? 'integer' : 'number'}'`],
      boolean: [`type: 'boolean'`],
      Date: ['...TIME_SCHEMA'],
      LocalDate: ['...DATE_SCHEMA'],
      'bigint[]': [`type: 'array'`, 'items: LONG_SCHEMA'],
      'number[]': [`type: 'array'`, `items: { type: 'integer' }`],
      'Array<string | null>': [`type: 'array'`, `items: { type: 'string', nullable: true }`],
    }[base] ?? [`type: 'string'`];
  return `{ ${[...parts, `description: ${str(c.column.columnComment)}`, ...(base === type ? [] : ['nullable: true'])].join(', ')} }`;
}

/** 响应 VO 在接口文档里的结构：VO 是接口，运行时没有字段元数据。 */
function respSchemaConst(name: string, voName: string, fields: ReadonlyArray<readonly [NodeColumn, boolean]>, n: Names): string {
  const properties = fields.map(([c, primary]) => `    ${key(c.column.javaField)}: ${respSchema(c, primary, n)},\n`).join('');
  return `/** 接口文档里的 ${voName}。 */
export const ${name}Schema: SchemaObject = {
  type: 'object',
  properties: {${properties === '' ? '' : `\n${properties}  `}},
};
`;
}

/** 请求字段在接口文档里的说明；BigDecimal 等按数字原文绑定，文档仍写数字。 */
function apiProperty(c: NodeColumn): string {
  const type = c.kind === 'decimal' && !c.collection ? `, type: 'number'` : '';
  return `@ApiProperty({ description: ${str(c.column.columnComment)}${type} })`;
}

/** 查询参数在接口文档里的声明：类型随 {@link pageQuery} 的绑定方法。 */
function queryDoc(c: NodeColumn): string {
  const { type, bind } = pageQuery(c);
  const range = type === 'TimeRange' || type === 'DateRange';
  const docType = { 'number | null': 'integer', 'bigint | null': 'integer', 'boolean | null': 'boolean' }[type] ?? 'string';
  const format = bind.startsWith('query.localDateTime(') ? `, format: 'date-time'` : bind.startsWith('query.localDate(') ? `, format: 'date'` : '';
  return `  @ApiQuery({ name: ${str(c.column.javaField)}, description: ${str(c.column.columnComment)}, type: '${docType}'${range ? ', isArray: true' : ''}${format}, required: false })\n`;
}

const PAGE_DOCS = `  @ApiQuery({ name: 'pageNo', description: '页码', type: 'integer', required: false })
  @ApiQuery({ name: 'pageSize', description: '每页条数', type: 'integer', required: false })
`;

/** 必填的编号参数；list 为逗号分隔或重复传递的多个编号。 */
function idDoc(name: string, description: string, list = false): string {
  return `@ApiQuery({ name: ${str(name)}, description: ${str(description)}, type: 'integer'${list ? ', isArray: true' : ''} })`;
}

/** 分页查询的参数绑定（QueryBinder）与条件（LambdaQueryWrapperX 的 xxxIfPresent）。 */
function pageQuery(c: NodeColumn): { type: string; bind: string; condition: string } {
  const name = str(c.column.javaField);
  const column = sqlColumn(c.column.columnName);
  const field = member('req', c.column.javaField);
  const condition = c.column.listOperationCondition;
  // BETWEEN：pageReqVO.vm 生成先 @Schema 后 @DateTimeFormat 的数组，下标写法的类型错误文案按这个顺序带两个注解
  if (condition === 'BETWEEN' && c.kind === 'time' && !c.collection) {
    return {
      type: 'TimeRange',
      bind: `query.timeRange(${name}, SCHEMA_THEN_DATE_TIME_FORMAT)`,
      condition: `betweenIfPresent(query, ${column}, ${field});`,
    };
  }
  if (condition === 'BETWEEN' && c.kind === 'date' && !c.collection) {
    return {
      type: 'DateRange',
      bind: `query.dateRange(${name}, SCHEMA_THEN_DATE_TIME_FORMAT)`,
      condition: `betweenIfPresent(query, ${column}, ${field});`,
    };
  }
  // 非 BETWEEN 的 DATE 列：pageReqVO.vm 生成只带 @Schema 的 LocalDate，只认 yyyy-MM-dd（QueryBinder#localDate）
  const binders: Partial<Record<Kind, [string, string]>> = {
    int: ['number', 'int'],
    long: ['bigint', 'long'],
    bool: ['boolean', 'bool'],
    date: ['string', 'localDate'],
  };
  // 非 BETWEEN 的 LocalDateTime：只带 @Schema，只认 ISO（T 写法），值为本地时间文本（QueryBinder#localDateTime）
  const localDateTime = c.column.javaType === 'LocalDateTime' && !c.collection ? (['string', 'localDateTime'] as const) : undefined;
  // LIKE 也一样：pageReqVO.vm 只有 BETWEEN 生成数组，LIKE 的 LocalDate、LocalDateTime 仍是标量 java.time 类型，绑定与 400 文案同上
  const temporal = c.collection ? undefined : localDateTime !== undefined ? 'dateTime' : c.kind === 'date' ? 'date' : undefined;
  const [type, method] =
    condition === 'LIKE' && temporal === undefined ? ['string', 'string'] : (localDateTime ?? binders[c.kind] ?? ['string', 'string']);
  let where = '';
  if (c.collection) {
    where = `jsonContainsIfPresent(query, ${column}, ${field}, ${condition === '!=' ? 'true' : 'false'});`;
  } else if (condition === '=' || condition === 'BETWEEN') {
    // 非时间字段的范围查询首版按相等处理
    where = `eqIfPresent(query, ${column}, ${field});`;
  } else if (['!=', '>', '>=', '<', '<='].includes(condition)) {
    where = `compareIfPresent(query, ${column}, ${str(condition === '!=' ? '<>' : condition)}, ${field});`;
  } else if (condition === 'LIKE') {
    // 日期的 LIKE 由 Node 自定（Java 生成的 Mapper 编译不过）：列按方言格式化成文本后与绑定的值比较，见 where.ts
    const like = temporal === 'date' ? 'localDateLikeIfPresent' : temporal === 'dateTime' ? 'localDateTimeLikeIfPresent' : 'likeIfPresent';
    where = `${like}(query, ${column}, ${field});`;
  }
  // LocalDate、LocalDateTime 标量：Java 的类型错误文案带字段上的 @Schema（pageReqVO.vm 每个字段都有）
  const annotated = method === 'localDate' || method === 'localDateTime' ? ', PAGE_REQ_VO_ANNOTATIONS' : '';
  return { type: `${type} | null`, bind: `query.${method}(${name}${annotated})`, condition: where };
}

/** 模型（repository 的行类型）里的固定属性：主键、BaseDO 与租户的字段，以及分页查询条件里的分页参数。 */
type FixedProperty = 'id' | 'tenantId' | 'creator' | 'createTime' | 'updater' | 'updateTime' | 'deleted' | 'page';

/**
 * BaseDO 与租户的物理列（CodegenBuilder.BASE_DO_FIELDS 对应的列）→ 模型里的固定属性与响应类型。按物理列判定：这些列由框架
 * 读写（insertAudit、updateAudit、applyTenant、markDeleted），与列配置里改成什么 Java 属性名无关；改名只影响 JSON 键。
 */
const BASE_COLUMNS: ReadonlyMap<string, { property: FixedProperty; type: string }> = new Map([
  ['tenant_id', { property: 'tenantId', type: 'bigint' }],
  ['creator', { property: 'creator', type: 'string | null' }],
  ['create_time', { property: 'createTime', type: 'Date' }],
  ['updater', { property: 'updater', type: 'string | null' }],
  ['update_time', { property: 'updateTime', type: 'Date' }],
  ['deleted', { property: 'deleted', type: 'boolean' }],
]);

/** 包内各文件共用的名字。 */
interface Names {
  readonly struct: string;
  readonly business: string;
  readonly errorCode: string;
  readonly tableConst: string;
  readonly pkColumn: string;
  readonly pkField: string;
  /**
   * 固定属性在生成物里的名字：默认同 {@link FixedProperty}；普通列的 Java 属性名与之相同时（如业务列叫 creator）前面加 `$`，
   * 固定属性与业务属性各自对应自己的列（修订前按 javaField 判定固定列，业务列 creator 被当成审计列而一直不写）。
   */
  readonly fixed: Readonly<Record<FixedProperty, string>>;
  /** 重复的 Java 属性名与各自的列：一个 JSON 键带不了两个值，生成物照 Java 照常生成（编译不过），在模块说明里写明。 */
  readonly duplicates: ReadonlyArray<readonly [string, readonly string[]]>;
  readonly model: readonly NodeColumn[];
  readonly save: readonly NodeColumn[];
  readonly resp: ReadonlyArray<readonly [NodeColumn, boolean]>;
  readonly page: readonly NodeColumn[];
}

/** 不与 taken 里的名字相同的属性名：name 本身，或前面加若干个 `$`。 */
function freeName(name: string, taken: ReadonlySet<string>): string {
  let result = name;
  while (taken.has(result)) {
    result = `$${result}`;
  }
  return result;
}

function namesOf(ctx: GenContext): Names {
  const struct = typeName(ctx.simpleClassName);
  const upper = toUnderlineCase(struct).toUpperCase();
  const primary = ctx.primaryColumn;
  const owners = new Map<string, string[]>();
  for (const column of ctx.columns) {
    owners.set(column.javaField, [...(owners.get(column.javaField) ?? []), column.columnName]);
  }
  const model: NodeColumn[] = [];
  const resp: Array<[NodeColumn, boolean]> = [];
  const page: NodeColumn[] = [];
  for (const column of ctx.columns) {
    const fixed = column === primary || BASE_COLUMNS.has(column.columnName.toLowerCase());
    const c: NodeColumn = { column, kind: kindOf(column.javaType), collection: column.isCollection, fixed };
    if (!fixed) {
      if (primary === null && column.javaField === 'id') {
        continue; // 没有主键标记的 id 列：按主键读写（模型的 id）
      }
      model.push(c);
    }
    if (column.listOperationResult) {
      resp.push([c, column === primary]);
    }
    if (column.listOperation) {
      page.push(c);
    }
  }
  const modelFields = new Set(model.map((c) => c.column.javaField));
  const pageFields = new Set(page.map((c) => c.column.javaField));
  const fixedName = (property: FixedProperty): string => freeName(property, property === 'page' ? pageFields : modelFields);
  return {
    struct,
    business: ctx.table.businessName,
    errorCode: `${upper}_NOT_EXISTS`,
    tableConst: `${upper}_TABLE`,
    pkColumn: primary?.columnName ?? 'id',
    pkField: primary?.javaField ?? 'id',
    fixed: {
      id: fixedName('id'),
      tenantId: fixedName('tenantId'),
      creator: fixedName('creator'),
      createTime: fixedName('createTime'),
      updater: fixedName('updater'),
      updateTime: fixedName('updateTime'),
      deleted: fixedName('deleted'),
      page: fixedName('page'),
    },
    duplicates: [...owners].filter(([, columnNames]) => columnNames.length > 1),
    model,
    save: model.filter((c) => c.column.createOperation || c.column.updateOperation),
    resp,
    page,
  };
}

/** 按正文用到的名字生成 import：names 里 `type ` 开头的是类型。 */
function importLine(body: string, from: string, names: readonly string[]): string {
  const used = names.filter((name) => new RegExp(`\\b${name.replace(/^type /, '').replaceAll('$', '\\$')}\\b`).test(body));
  if (used.length === 0) {
    return '';
  }
  if (used.every((name) => name.startsWith('type '))) {
    return `import type { ${used.map((name) => name.slice(5)).join(', ')} } from '${from}';\n`;
  }
  return `import { ${used.join(', ')} } from '${from}';\n`;
}

function imports(body: string, groups: ReadonlyArray<readonly [string, readonly string[]]>): string {
  const external = groups.filter(([from]) => !from.startsWith('.')).map(([from, names]) => importLine(body, from, names));
  const local = groups.filter(([from]) => from.startsWith('.')).map(([from, names]) => importLine(body, from, names));
  return `${external.join('')}\n${local.join('')}`;
}

const FRAMEWORK = '../../framework';

/** 主表的一张子表在生成物里的名字（子表的 repository 单独成文件，主表 service、controller 引用）。 */
interface SubInfo {
  readonly sub: GenSub;
  readonly ctx: GenContext;
  readonly n: Names;
  /** 子表类型名（DO）。 */
  readonly s: string;
  readonly repoVar: string;
  /** 子表文件的前缀：`{业务}.{子表 strike case}`。 */
  readonly base: string;
  /** 请求里的子表数据类型与解析函数。 */
  readonly item: string;
  readonly parseItems: string;
  readonly resp: string;
  readonly respVO: string;
  readonly join: string;
  /** 主表 service、controller 里子表方法名的中缀：子表规范化类名。 */
  readonly name: string;
  readonly valuesMethod: string;
}

/** 子表当作一张单表计算名字：沿用 {@link namesOf}，只替换表与列。 */
function subContext(ctx: GenContext, sub: GenSub): GenContext {
  return {
    ...ctx,
    table: sub.table,
    columns: sub.columns,
    primaryColumn: sub.primaryColumn,
    treeParentColumn: null,
    treeNameColumn: null,
    subs: [],
    simpleClassName: sub.simpleClassName,
    simpleClassNameUnderlineCase: sub.simpleClassNameUnderlineCase,
    classNameVar: sub.classNameVar,
    simpleClassNameStrikeCase: sub.simpleClassNameStrikeCase,
  };
}

function subInfos(ctx: GenContext): SubInfo[] {
  return ctx.subs.map((sub) => {
    const subCtx = subContext(ctx, sub);
    const n = namesOf(subCtx);
    const s = n.struct;
    const lower = lowerFirst(s);
    return {
      sub,
      ctx: subCtx,
      n,
      s,
      repoVar: `${lower}Repository`,
      base: `${ctx.table.businessName}.${sub.simpleClassNameStrikeCase}`,
      item: `${s}Item`,
      parseItems: sub.many ? `parse${s}Items` : `parse${s}Item`,
      resp: `${lower}Resp`,
      respVO: `${s}RespVO`,
      join: sub.joinName,
      name: upperFirst(sub.simpleClassName.replace(/[^A-Za-z0-9_$]/g, '_')),
      valuesMethod: `${lower}Values`,
    };
  });
}

/** 表访问文件的角色：单表（含主表），树表（列表、父级查询），主子表的子表（按关联字段查询、删除）。 */
type RepoRole = { readonly kind: 'plain' } | { readonly kind: 'tree'; readonly parent: GenColumn; readonly name: GenColumn } | { readonly kind: 'sub'; readonly sub: GenSub; readonly erp: boolean };

function repositoryFile(ctx: GenContext, n: Names, role: RepoRole = { kind: 'plain' }): string {
  const s = n.struct;
  const f = n.fixed;
  const columns = [n.pkColumn, ...n.model.map((c) => c.column.columnName), 'tenant_id', 'creator', 'create_time', 'updater', 'update_time', 'deleted'];
  const pageFields = n.page.map((c) => `  ${key(c.column.javaField)}: ${pageQuery(c).type};\n`).join('');
  const pkOrder = `[[${sqlColumn(n.pkColumn)}, 'DESC']]`;
  let queryBlock: string;
  let methods: string;
  if (role.kind === 'sub') {
    // Mapper：selectListBy / selectBy（一对一）/ selectPage(page, join)（ERP）/ deleteBy / deleteBys
    const join = role.sub.joinName;
    const joinColumn = role.sub.joinColumn.columnName;
    const eq = `\`\${${sqlColumn(joinColumn)}} = :joinId\``;
    queryBlock = '';
    methods = `
  /** selectListBy${join}：关联字段等于 joinId 的全部子表记录。 */
  async selectListBy${join}(manager: EntityManager, clock: ZoneClock, ts: TenantScope, joinId: bigint): Promise<${s}[]> {
    const rows = await this.select(manager, ts)
      .select(selectColumnsAs(manager, 't', COLUMNS))
      .andWhere(${eq}, { joinId: sqlValue(joinId) })
      .getRawMany<Row>();
    return rows.map((row) => to${s}(row, clock));
  }

  /** selectBy${join}：一对一时按关联字段取一条。 */
  async selectBy${join}(manager: EntityManager, clock: ZoneClock, ts: TenantScope, joinId: bigint): Promise<${s} | null> {
    const rows = await this.select(manager, ts)
      .select(selectColumnsAs(manager, 't', COLUMNS))
      .andWhere(${eq}, { joinId: sqlValue(joinId) })
      .limit(1)
      .getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : to${s}(row, clock);
  }
${
  role.erp
    ? `
  /** selectPage(reqVO, ${comment(role.sub.joinColumn.javaField)})：ERP 子表按关联字段分页，按编号倒序。 */
  selectPageBy${join}(manager: EntityManager, clock: ZoneClock, ts: TenantScope, page: PageParam, joinId: bigint): Promise<PageResult<${s}>> {
    return selectPage(
      () => this.select(manager, ts).andWhere(${eq}, { joinId: sqlValue(joinId) }),
      selectColumnsAs(manager, 't', COLUMNS),
      ${pkOrder},
      page,
      (row) => to${s}(row, clock),
    );
  }
`
    : ''
}
  /** deleteBy${join}：按关联字段逻辑删除（Wrapper 删除，不填充审计列）。 */
  deleteBy${join}(manager: EntityManager, ts: TenantScope, joinId: bigint): Promise<number> {
    const query = applyTenant(manager.createQueryBuilder().update(${n.tableConst}), ts);
    return markDeleted(query.andWhere(\`\${quoteIdentifier(manager, ${str(joinColumn)})} = :joinId\`, { joinId: sqlValue(joinId) }));
  }

  /** deleteBy${join}s：按一批关联字段逻辑删除；空集合不执行。 */
  deleteBy${join}s(manager: EntityManager, ts: TenantScope, joinIds: readonly bigint[]): Promise<number> {
    if (joinIds.length === 0) {
      return Promise.resolve(0);
    }
    const query = applyTenant(manager.createQueryBuilder().update(${n.tableConst}), ts);
    return markDeleted(query.andWhere(\`\${quoteIdentifier(manager, ${str(joinColumn)})} IN (:...joinIds)\`, { joinIds: sqlValue(joinIds) }));
  }
`;
  } else {
    const conditions = n.page
      .map((c) => pageQuery(c).condition)
      .filter((condition) => condition !== '')
      .map((condition) => `        ${condition}\n`)
      .join('');
    if (role.kind === 'tree') {
      const parent = role.parent.columnName;
      const parentField = upperFirst(role.parent.javaField);
      const nameField = upperFirst(role.name.javaField);
      queryBlock = `/** ${comment(ctx.table.classComment)}列表查询条件（树表没有分页）。 */
${pageFields === '' ? `export type ${s}ListQuery = Record<string, never>;` : `export interface ${s}ListQuery {\n${pageFields}}`}

`;
      methods = `
  /** 列表（树表不分页），按编号倒序。 */
  async selectList(manager: EntityManager, clock: ZoneClock, ts: TenantScope, ${conditions === '' ? '_req' : 'req'}: ${s}ListQuery): Promise<${s}[]> {
    const query = this.select(manager, ts);
${conditions}    const rows = await query
      .select(selectColumnsAs(manager, 't', COLUMNS))
      .orderBy(${sqlColumn(n.pkColumn)}, 'DESC')
      .getRawMany<Row>();
    return rows.map((row) => to${s}(row, clock));
  }

  /** selectCountBy${parentField}：子${comment(ctx.table.classComment)}数量。 */
  selectCountBy${parentField}(manager: EntityManager, ts: TenantScope, parentId: bigint): Promise<bigint> {
    return selectCount(this.select(manager, ts).andWhere(\`\${${sqlColumn(parent)}} = :parentId\`, { parentId: sqlValue(parentId) }));
  }

  /** selectBy${parentField}And${nameField}：同一父级下按名字取一条。 */
  async selectBy${parentField}And${nameField}(
    manager: EntityManager,
    clock: ZoneClock,
    ts: TenantScope,
    parentId: bigint,
    name: string,
  ): Promise<${s} | null> {
    const rows = await this.select(manager, ts)
      .select(selectColumnsAs(manager, 't', COLUMNS))
      .andWhere(\`\${${sqlColumn(parent)}} = :parentId\`, { parentId: sqlValue(parentId) })
      .andWhere(\`\${${sqlColumn(role.name.columnName)}} = :name\`, { name })
      .limit(1)
      .getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : to${s}(row, clock);
  }
`;
    } else {
      queryBlock = `/** ${comment(ctx.table.classComment)}分页查询条件。 */
export interface ${s}PageQuery {
  ${f.page}: PageParam;
${pageFields}}

`;
      methods = `
  /** 分页，按编号倒序。 */
  selectPage(manager: EntityManager, clock: ZoneClock, ts: TenantScope, req: ${s}PageQuery): Promise<PageResult<${s}>> {
    return selectPage(
      () => {
        const query = this.select(manager, ts);
${conditions}        return query;
      },
      selectColumnsAs(manager, 't', COLUMNS),
      ${pkOrder},
      req.${f.page},
      (row) => to${s}(row, clock),
    );
  }
`;
    }
  }
  const body = `export const ${n.tableConst} = ${str(ctx.table.tableName)};

type Row = Record<string, unknown>;

/** ${comment(ctx.table.classComment)} DO：继承 BaseDO，按租户隔离。 */
export interface ${s} {
  ${f.id}: bigint;
${n.model.map((c) => `  /** ${comment(c.column.columnComment)} */\n  ${key(c.column.javaField)}: ${modelType(c)} | null;\n`).join('')}  ${f.tenantId}: bigint;
  ${f.creator}: string | null;
  ${f.createTime}: Date;
  ${f.updater}: string | null;
  ${f.updateTime}: Date;
  ${f.deleted}: boolean;
}

/** 读出的列（投影时按方言加引号，读出的键为原列名）。 */
const COLUMNS = [${columns.map((column) => str(column)).join(', ')}];

function to${s}(row: Row, clock: ZoneClock): ${s} {
  return {
    ${f.id}: toBigInt(${member('row', n.pkColumn)}),
${n.model.map((c) => `    ${key(c.column.javaField)}: ${fromRow(c)},\n`).join('')}    ${f.tenantId}: toBigInt(row.tenant_id),
    ${f.creator}: toStringOrNull(row.creator),
    ${f.createTime}: clock.parse(String(row.create_time)),
    ${f.updater}: toStringOrNull(row.updater),
    ${f.updateTime}: clock.parse(String(row.update_time)),
    ${f.deleted}: bitToBoolean(row.deleted),
  };
}

${queryBlock}@Injectable()
export class ${s}Repository {
  private select(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(${n.tableConst}, 't'), ts, 't'), 't');
  }

  async selectById(manager: EntityManager, clock: ZoneClock, ts: TenantScope, id: bigint): Promise<${s} | null> {
    const rows = await this.select(manager, ts)
      .select(selectColumnsAs(manager, 't', COLUMNS))
      .andWhere(\`\${${sqlColumn(n.pkColumn)}} = :id\`, { id: sqlValue(id) })
      .limit(1)
      .getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : to${s}(row, clock);
  }

${methods}
  insert(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, ${n.tableConst}, values);
  }

  updateById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = applyTenant(notDeleted(manager.createQueryBuilder().update(${n.tableConst})), ts);
    return executeUpdate(query.andWhere(\`\${quoteIdentifier(manager, ${str(n.pkColumn)})} = :id\`, { id: sqlValue(id) }), values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）；空集合不执行。 */
  deleteByIds(manager: EntityManager, ts: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    const query = applyTenant(manager.createQueryBuilder().update(${n.tableConst}), ts);
    return markDeleted(query.andWhere(\`\${quoteIdentifier(manager, ${str(n.pkColumn)})} IN (:...ids)\`, { ids: sqlValue(ids) }), audit);
  }
}
`;
  return (
    `/**\n * ${comment(ctx.table.classComment)}（${comment(ctx.table.tableName)}）表访问，由代码生成器生成。\n */\n` +
    imports(body, [
      ['@nestjs/common', ['Injectable']],
      ['typeorm', ['type EntityManager', 'type ObjectLiteral', 'type SelectQueryBuilder']],
      [
        `${FRAMEWORK}/db/columns.js`,
        [
          'bitToBoolean',
          'executeUpdate',
          'insertRow',
          'markDeleted',
          'notDeleted',
          'nullableOf',
          'sqlValue',
          'toBigInt',
          'toBigIntOrNull',
          'toInt',
          'toIntListOrNull',
          'toLocalDate',
          'toLongListOrNull',
          'toStringListOrNull',
          'toStringOrNull',
        ],
      ],
      [`${FRAMEWORK}/db/dialect.js`, ['qualifiedColumn', 'quoteIdentifier', 'selectColumnsAs']],
      [
        `${FRAMEWORK}/db/where.js`,
        [
          'betweenIfPresent',
          'compareIfPresent',
          'eqIfPresent',
          'jsonContainsIfPresent',
          'likeIfPresent',
          'localDateLikeIfPresent',
          'localDateTimeLikeIfPresent',
          'selectCount',
          'selectPage',
        ],
      ],
      [`${FRAMEWORK}/db/zone-clock.js`, ['type ZoneClock']],
      [`${FRAMEWORK}/common/pojo/page-param.js`, ['type PageParam']],
      [`${FRAMEWORK}/common/pojo/page-result.js`, ['type PageResult']],
      [`${FRAMEWORK}/common/util/date/local-date.js`, ['type LocalDate']],
      [`${FRAMEWORK}/tenant/tenant-scope.js`, ['applyTenant', 'type TenantScope']],
      [`${FRAMEWORK}/web/binding/request-params.js`, ['type DateRange', 'type TimeRange']],
    ]) +
    '\n' +
    body
  );
}

/** 方法体：需要事务时放进 `transaction(this.dataSource, async (manager) => {...})`（Java 的 @Transactional），否则用 `this.manager`。 */
function inManager(tx: boolean, build: (manager: string) => string): string {
  if (!tx) {
    return build('this.manager');
  }
  const inner = build('manager').replace(/^(?=.)/gm, '  ');
  return `    return transaction(this.dataSource, async (manager) => {\n${inner}    });\n`;
}

/** 子表的列值写入（子表一行的请求数据 → 待写入的列）。 */
function subValuesMethod(si: SubInfo): string {
  return `
  private ${si.valuesMethod}(item: ${si.item}): Record<string, unknown> {
    const values: Record<string, unknown> = {};
${si.n.model.map((c) => `    setIfNotNull(values, ${str(c.column.columnName)}, ${toColumnValue(c, 'item')});\n`).join('')}    return values;
  }
`;
}

/** 非 ERP 主子表：子表数据随主表保存（serviceImpl.vm 的 create/update/deleteXxxList、deleteXxxByYyy）。 */
function cascadeSubMethods(si: SubInfo): string {
  const { sub, n, item, repoVar, join, name } = si;
  const pk = member('item', n.pkField);
  const joinColumn = str(sub.joinColumn.columnName);
  const operatorArgs = 'manager: EntityManager, ts: TenantScope, operator: bigint | null, joinId: bigint';
  const common = `  /** 新增${comment(sub.table.classComment)}一行：关联字段取主表编号。 */
  private async insert${name}(${operatorArgs}, item: ${item}): Promise<void> {
    const values: Record<string, unknown> = { tenant_id: ts.insertId(), ...insertAudit(this.clock.format(new Date()), operator), ...this.${si.valuesMethod}(item) };
    values[${joinColumn}] = joinId;
    if (${pk} !== null && ${pk} !== 0n) {
      values[${str(n.pkColumn)}] = ${pk};
    }
    await this.${repoVar}.insert(manager, values);
  }

  /** 更新${comment(sub.table.classComment)}一行（按子表编号）。 */
  private async update${name}Row(${operatorArgs}, id: bigint, item: ${item}): Promise<void> {
    const values: Record<string, unknown> = { ...updateAudit(this.clock.format(new Date()), operator), ...this.${si.valuesMethod}(item) };
    values[${joinColumn}] = joinId;
    await this.${repoVar}.updateById(manager, ts, id, values);
  }
`;
  if (sub.many) {
    // createXxxList / updateXxxList：旧数据与新数据按编号比较（diffList），新增、修改、删除
    return `${common}
  private async create${name}List(${operatorArgs}, items: ReadonlyArray<${item} | null> | null): Promise<void> {
    for (const item of this.require${name}Items(items ?? [])) {
      await this.insert${name}(manager, ts, operator, joinId, item);
    }
  }

  /** updateXxxList：与旧数据按编号比较，先新增、再更新、最后删除；请求没有带列表时报错，不当作清空。 */
  private async update${name}List(${operatorArgs}, items: ReadonlyArray<${item} | null> | null): Promise<void> {
    if (items === null) {
      throw new SystemError(${str(`${sub.fieldName} 为 null`)});
    }
    const creates = this.require${name}Items(items);
    const updates: Array<[bigint, ${item}]> = [];
    const removed: bigint[] = [];
    for (const old of await this.${repoVar}.selectListBy${join}(manager, this.clock, ts, joinId)) {
      const index = creates.findIndex((item) => ${pk} === old.${n.fixed.id});
      if (index < 0) {
        removed.push(old.${n.fixed.id});
      } else {
        updates.push([old.${n.fixed.id}, creates.splice(index, 1)[0] as ${item}]);
      }
    }
    for (const item of creates) {
      await this.insert${name}(manager, ts, operator, joinId, item);
    }
    for (const [id, item] of updates) {
      await this.update${name}Row(manager, ts, operator, joinId, id, item);
    }
    await this.${repoVar}.deleteByIds(manager, ts, removed, updateAudit(this.clock.format(new Date()), operator));
  }

  /** 列表含 null 成员时按系统异常，事务回滚（Java 遍历设置关联字段时抛空指针）。 */
  private require${name}Items(items: ReadonlyArray<${item} | null>): ${item}[] {
    return items.map((item) => {
      if (item === null) {
        throw new SystemError(${str(`${sub.fieldName} 含 null 成员`)});
      }
      return item;
    });
  }
`;
  }
  // 一对一：createXxx 为空时不处理；updateXxx 是 insertOrUpdate
  return `${common}
  private async create${name}(${operatorArgs}, item: ${item} | null): Promise<void> {
    if (item === null) {
      return;
    }
    await this.insert${name}(manager, ts, operator, joinId, item);
  }

  /** updateXxx：insertOrUpdate，子表编号存在则更新，否则新增。 */
  private async update${name}(${operatorArgs}, item: ${item} | null): Promise<void> {
    if (item === null) {
      return;
    }
    const id = ${pk};
    if (id !== null && (await this.${repoVar}.selectById(manager, this.clock, ts, id)) !== null) {
      await this.update${name}Row(manager, ts, operator, joinId, id, item);
    } else {
      await this.insert${name}(manager, ts, operator, joinId, item);
    }
  }
`;
}

/** ERP 主子表：子表的分页与单条增删改查（serviceImpl.vm 的 templateType == 11 分支）。 */
function erpSubMethods(si: SubInfo): string {
  const { sub, n, item, repoVar, join, name, s } = si;
  const subComment = comment(sub.table.classComment);
  const upper = n.errorCode.replace(/_NOT_EXISTS$/, '');
  const pk = member('req', n.pkField);
  // 一对一时保证只有一条，不能重复插入
  const exists = sub.many
    ? ''
    : `    // 校验是否已经存在
    const joinId = ${member('req', sub.joinColumn.javaField)};
    if (joinId !== null && (await this.${repoVar}.selectBy${join}(this.manager, this.clock, ts, joinId)) !== null) {
      throw exception(ErrorCodes.${upper}_EXISTS);
    }
`;
  return `  /** 获得${subComment}分页，按编号倒序。 */
  get${name}Page(ts: TenantScope, page: PageParam, joinId: bigint): Promise<PageResult<${s}>> {
    return this.${repoVar}.selectPageBy${join}(this.manager, this.clock, ts, page, joinId);
  }

  /** 创建${subComment}。 */
  async create${name}(ts: TenantScope, operator: bigint | null, req: ${item}): Promise<bigint> {
${exists}    const values: Record<string, unknown> = { tenant_id: ts.insertId(), ...insertAudit(this.clock.format(new Date()), operator), ...this.${si.valuesMethod}(req) };
    if (${pk} !== null && ${pk} !== 0n) {
      values[${str(n.pkColumn)}] = ${pk};
    }
    return insertedId(${pk}, await this.${repoVar}.insert(this.manager, values));
  }

  /** 更新${subComment}。 */
  async update${name}(ts: TenantScope, operator: bigint | null, req: ${item}): Promise<void> {
    const id = await this.validate${name}Exists(ts, ${pk});
    const values: Record<string, unknown> = { ...updateAudit(this.clock.format(new Date()), operator), ...this.${si.valuesMethod}(req) };
    await this.${repoVar}.updateById(this.manager, ts, id, values);
  }

  /** 删除${subComment}。 */
  async delete${name}(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
    await this.${repoVar}.deleteByIds(this.manager, ts, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** 批量删除${subComment}：不校验是否存在。 */
  async delete${name}List(ts: TenantScope, operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.${repoVar}.deleteByIds(this.manager, ts, ids, updateAudit(this.clock.format(new Date()), operator));
  }

  /** 获得${subComment}。 */
  get${name}(ts: TenantScope, id: bigint): Promise<${s} | null> {
    return this.${repoVar}.selectById(this.manager, this.clock, ts, id);
  }

  private async validate${name}Exists(ts: TenantScope, id: bigint | null): Promise<bigint> {
    if (id === null || (await this.get${name}(ts, id)) === null) {
      throw exception(ErrorCodes.${upper}_NOT_EXISTS);
    }
    return id;
  }
`;
}

function serviceFile(ctx: GenContext, n: Names, subs: readonly SubInfo[]): string {
  const s = n.struct;
  const pk = member('req', n.pkField);
  const setValues = n.save.map((c) => `    setIfNotNull(values, ${str(c.column.columnName)}, ${toColumnValue(c)});\n`).join('');
  const classComment = comment(ctx.table.classComment);
  const upper = n.errorCode.replace(/_NOT_EXISTS$/, '');
  const erp = ctx.table.templateType === CodegenTemplateType.MASTER_ERP;
  // 非 ERP 主子表：创建、更新在事务里带着子表；任何主子表的删除都级联子表
  const cascade = subs.length > 0 && !erp;
  const tree = ctx.treeParentColumn !== null && ctx.treeNameColumn !== null ? { parent: ctx.treeParentColumn, name: ctx.treeNameColumn } : null;
  const treeParent = tree === null ? '' : upperFirst(tree.parent.javaField);
  const treeName = tree === null ? '' : upperFirst(tree.name.javaField);
  const parses = cascade
    ? subs.map((si, index) => `    const items${index} = ${si.parseItems}(${member('req', si.sub.fieldName)}, ${str(si.sub.fieldName)});\n`).join('')
    : '';
  const treeCheck = (id: string): string =>
    tree === null
      ? ''
      : `    // 校验${comment(tree.parent.columnComment)}的有效性
    await this.validateParent${s}(ts, ${id}, ${member('req', tree.parent.javaField)});
    // 校验${comment(tree.name.columnComment)}的唯一性
    await this.validate${s}${treeName}Unique(ts, ${id}, ${member('req', tree.parent.javaField)}, ${member('req', tree.name.javaField)});
`;
  const subCall = (method: 'create' | 'update'): string =>
    subs.map((si, i) => `    await this.${method}${si.name}${si.sub.many ? 'List' : ''}(manager, ts, operator, id, items${i});\n`).join('');
  const deleteSubs = (suffix: string, id: string): string =>
    subs.map((si) => `    await this.${si.repoVar}.deleteBy${si.join}${suffix}(manager, ts, ${id});\n`).join('');
  const creating = inManager(cascade, (m) => {
    const insert = `insertedId(${pk}, await this.repository.insert(${m}, values))`;
    return `${parses}${treeCheck('null')}    const values: Record<string, unknown> = { tenant_id: ts.insertId(), ...insertAudit(this.clock.format(new Date()), operator) };
    if (${pk} !== null && ${pk} !== 0n) {
      values[${str(n.pkColumn)}] = ${pk};
    }
${setValues}${cascade ? `    const id = ${insert};\n${subCall('create')}    return id;\n` : `    return ${insert};\n`}`;
  });
  const updating = inManager(
    cascade,
    (m) => `    const id = await this.validate${s}Exists(ts, ${pk});
${parses}${treeCheck('id')}    const values: Record<string, unknown> = { ...updateAudit(this.clock.format(new Date()), operator) };
${setValues}    await this.repository.updateById(${m}, ts, id, values);
${cascade ? subCall('update') : ''}`,
  );
  const deleting = inManager(
    subs.length > 0,
    (m) => `    await this.validate${s}Exists(ts, id);
${
  tree === null
    ? ''
    : `    // 校验是否有子${classComment}
    if ((await this.repository.selectCountBy${treeParent}(${m}, ts, id)) > 0n) {
      throw exception(ErrorCodes.${upper}_EXITS_CHILDREN);
    }
`
}    await this.repository.deleteByIds(${m}, ts, [id], updateAudit(this.clock.format(new Date()), operator));
${deleteSubs('', 'id')}`,
  );
  const deletingList = inManager(
    subs.length > 0,
    (m) => `    await this.repository.deleteByIds(${m}, ts, ids, updateAudit(this.clock.format(new Date()), operator));
${deleteSubs('s', 'ids')}`,
  );
  // 树表没有批量删除
  const deleteList =
    tree === null
      ? `
  /** 批量删除${classComment}：不校验是否存在，空集合什么都不做。 */
  ${subs.length > 0 ? '' : 'async '}delete${s}List(ts: TenantScope, operator: bigint | null, ids: readonly bigint[]): Promise<void> {
${deletingList}  }
`
      : '';
  const reading =
    tree === null
      ? `  /** 获得${classComment}分页，按编号倒序。 */
  get${s}Page(ts: TenantScope, req: ${s}PageQuery): Promise<PageResult<${s}>> {
    return this.repository.selectPage(this.manager, this.clock, ts, req);
  }
`
      : `  /** 获得${classComment}列表（树表不分页），按编号倒序。 */
  get${s}List(ts: TenantScope, req: ${s}ListQuery): Promise<${s}[]> {
    return this.repository.selectList(this.manager, this.clock, ts, req);
  }
`;
  const treeMethods =
    tree === null
      ? ''
      : `
  /** validateParentXxx：父级可以是根（0），不能是自己，必须存在，且不能是自己的子孙（避免环路）。 */
  private async validateParent${s}(ts: TenantScope, id: bigint | null, parentId: bigint | null): Promise<void> {
    if (parentId === null || parentId === 0n) {
      return;
    }
    // 1. 不能设置自己为父${classComment}
    if (id === parentId) {
      throw exception(ErrorCodes.${upper}_PARENT_ERROR);
    }
    // 2. 父${classComment}不存在
    let parent = await this.get${s}(ts, parentId);
    if (parent === null) {
      throw exception(ErrorCodes.${upper}_PARENT_NOT_EXITS);
    }
    // 3. 递归校验父${classComment}，如果父${classComment}是自己的子${classComment}，则报错，避免形成环路
    if (id === null) {
      return;
    }
    for (let i = 0; i < 32767; i++) {
      const next = ${member('parent', tree.parent.javaField)};
      if (id === next) {
        throw exception(ErrorCodes.${upper}_PARENT_IS_CHILD);
      }
      if (next === null || next === 0n) {
        break;
      }
      parent = await this.get${s}(ts, next);
      if (parent === null) {
        break;
      }
    }
  }

  /** validateXxxYyyUnique：同一父级下名字不能重复。 */
  private async validate${s}${treeName}Unique(ts: TenantScope, id: bigint | null, parentId: bigint | null, name: string | null): Promise<void> {
    if (parentId === null || name === null) {
      return;
    }
    const existing = await this.repository.selectBy${treeParent}And${treeName}(this.manager, this.clock, ts, parentId, name);
    if (existing === null) {
      return;
    }
    // 如果 id 为空，说明不用比较是否为相同 id 的${classComment}
    if (id === null || existing.${n.fixed.id} !== id) {
      throw exception(ErrorCodes.${upper}_${toUnderlineCase(tree.name.javaField).toUpperCase()}_DUPLICATE);
    }
  }
`;
  const subReads = subs
    .map((si) => {
      const head = `
  // ==================== 子表（${comment(si.sub.table.classComment)}） ====================
`;
      if (erp) {
        return `${head}\n${erpSubMethods(si)}${subValuesMethod(si)}`;
      }
      const getter = si.sub.many
        ? `  /** 获得${comment(si.sub.table.classComment)}列表。 */
  get${si.name}ListBy${si.join}(ts: TenantScope, joinId: bigint): Promise<${si.s}[]> {
    return this.${si.repoVar}.selectListBy${si.join}(this.manager, this.clock, ts, joinId);
  }
`
        : `  /** 获得${comment(si.sub.table.classComment)}。 */
  get${si.name}By${si.join}(ts: TenantScope, joinId: bigint): Promise<${si.s} | null> {
    return this.${si.repoVar}.selectBy${si.join}(this.manager, this.clock, ts, joinId);
  }
`;
      return `${head}\n${getter}\n${cascadeSubMethods(si)}${subValuesMethod(si)}`;
    })
    .join('');
  const body = `@Injectable()
export class ${s}Service {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(${s}Repository) private readonly repository: ${s}Repository,
${subs.map((si) => `    @Inject(${si.s}Repository) private readonly ${si.repoVar}: ${si.s}Repository,\n`).join('')}    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** 创建${classComment}：请求里的编号非 null、非 0 时照写；null 字段不写（取列默认值）。 */
  ${cascade ? '' : 'async '}create${s}(ts: TenantScope, operator: bigint | null, req: ${s}SaveReqVO): Promise<bigint> {
${creating}  }

  /** 更新${classComment}：只写非 null 的字段。 */
  ${cascade ? '' : 'async '}update${s}(ts: TenantScope, operator: bigint | null, req: ${s}SaveReqVO): Promise<void> {
${updating}  }

  /** 删除${classComment}。 */
  ${subs.length > 0 ? '' : 'async '}delete${s}(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
${deleting}  }
${deleteList}
  /** 获得${classComment}。 */
  get${s}(ts: TenantScope, id: bigint): Promise<${s} | null> {
    return this.repository.selectById(this.manager, this.clock, ts, id);
  }

${reading}
  private async validate${s}Exists(ts: TenantScope, id: bigint | null): Promise<bigint> {
    if (id === null || (await this.get${s}(ts, id)) === null) {
      throw exception(ErrorCodes.${n.errorCode});
    }
    return id;
  }
${treeMethods}${subReads}}
`;
  return (
    `/**\n * ${classComment} Service，由代码生成器生成。\n */\n` +
    imports(body, [
      ['@nestjs/common', ['Inject', 'Injectable']],
      ['typeorm', ['DataSource', 'type EntityManager']],
      [`${FRAMEWORK}/db/columns.js`, ['insertAudit', 'insertedId', 'jsonArrayText', 'setIfNotNull', 'updateAudit']],
      [`${FRAMEWORK}/db/database.js`, ['transaction']],
      [`${FRAMEWORK}/db/zone-clock.js`, ['ZoneClock']],
      [`${FRAMEWORK}/common/exception/service-exception.js`, ['exception', 'SystemError']],
      [`${FRAMEWORK}/common/pojo/page-param.js`, ['type PageParam']],
      [`${FRAMEWORK}/common/pojo/page-result.js`, ['type PageResult']],
      [`${FRAMEWORK}/tenant/tenant-scope.js`, ['type TenantScope']],
      [`${FRAMEWORK}/web/json/json-decode.js`, ['localDateTimeText']],
      [`./${n.business}.dto.js`, [`type ${s}SaveReqVO`, ...subs.flatMap((si) => [`type ${si.item}`, si.parseItems])]],
      [`./${n.business}.error-code.js`, ['ErrorCodes']],
      [`./${n.business}.repository.js`, [`type ${s}`, `type ${s}ListQuery`, `type ${s}PageQuery`, `${s}Repository`]],
      ...subs.map((si): [string, string[]] => [`./${si.base}.repository.js`, [`type ${si.s}`, `${si.s}Repository`]]),
    ]) +
    '\n' +
    body
  );
}

/** 子表一行的请求数据与响应（Java 直接用 XxxDO）：类（字段按列类型绑定）、从请求体里的 JSON 值解析的函数、响应 VO。 */
function subDtoSection(si: SubInfo): string {
  const { n, s, item } = si;
  const pkKey = key(n.pkField);
  const fields = n.model
    .map((c) => {
      const { kind, type } = dtoField(c);
      return `\n  /** ${comment(c.column.columnComment)} */\n  ${apiProperty(c)}\n  @Field(${str(kind)})\n  ${key(c.column.javaField)}!: ${type} | null;\n`;
    })
    .join('');
  const read = (name: string, kind: string): string =>
    `coerceField(${str(kind)}, ${member('source', name)} ?? null, \`\${path}.${name.replaceAll('\\', '\\\\').replaceAll('`', '\\`').replaceAll('$', '\\$')}\`)`;
  const parsed = [
    `    ${pkKey}: ${read(n.pkField, 'long')} as bigint | null,\n`,
    ...n.model.map((c) => {
      const { kind, type } = dtoField(c);
      return `    ${key(c.column.javaField)}: ${read(c.column.javaField, kind)} as ${type} | null,\n`;
    }),
  ].join('');
  // 响应：编号、业务字段与 BaseDO 的审计字段（物理列认定，同主表）
  const primaryEntry: Array<[NodeColumn, boolean]> =
    si.ctx.primaryColumn === null ? [] : [[{ column: si.ctx.primaryColumn, kind: 'long', collection: false, fixed: true }, true]];
  const resp: Array<[NodeColumn, boolean]> = [
    ...primaryEntry,
    ...n.model.map((c): [NodeColumn, boolean] => [c, false]),
    ...si.ctx.columns
      .filter((column) => BASE_COLUMNS.has(column.columnName.toLowerCase()) && column.columnName.toLowerCase() !== 'deleted')
      .map((column): [NodeColumn, boolean] => [{ column, kind: kindOf(column.javaType), collection: column.isCollection, fixed: true }, false]),
  ];
  const respFields = resp.map(([c, primary]) => `  /** ${comment(c.column.columnComment)} */\n  ${key(c.column.javaField)}: ${respField(c, primary, n).type};\n`).join('');
  const respValues = resp.map(([c, primary]) => `    ${key(c.column.javaField)}: ${respField(c, primary, n).value},\n`).join('');
  const parseOne = `/** 解析请求体里的${comment(si.sub.table.classComment)}一行（Jackson 按 DO 绑定，字段不校验）。 */
function parse${s}Row(value: unknown, path: string): ${item} {
  if (typeof value !== 'object' || value === null || Array.isArray(value) || value instanceof JsonNumber) {
    throw typeMismatch(path);
  }
  const source = value as Record<string, JsonValue>;
  return {
${parsed}  };
}`;
  const parseMany = si.sub.many
    ? `/** 解析请求体里的${comment(si.sub.table.classComment)}列表；缺省为 null，null 成员保留。 */
export function parse${s}Items(value: unknown, path: string): Array<${item} | null> | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (!Array.isArray(value)) {
    throw typeMismatch(path);
  }
  return value.map((row, index) => (row === null ? null : parse${s}Row(row, \`\${path}[\${index}]\`)));
}`
    : `/** 解析请求体里的${comment(si.sub.table.classComment)}（一对一）；缺省为 null。 */
export function parse${s}Item(value: unknown, path: string): ${item} | null {
  return value === null || value === undefined ? null : parse${s}Row(value, path);
}`;
  return `
/** ${comment(si.sub.table.classComment)}（子表）一行的请求数据。 */
export class ${item} {
  @Field('long')
  ${pkKey}!: bigint | null;
${fields}}

${parseOne}

${parseMany}

/** ${comment(si.sub.table.classComment)}（子表）Response VO。 */
export interface ${si.respVO} {
${respFields}}

export function ${si.resp}(row: ${s}): ${si.respVO} {
  return {
${respValues}  };
}

${respSchemaConst(si.resp, si.respVO, resp, n)}`;
}

function dtoFile(ctx: GenContext, n: Names, subs: readonly SubInfo[]): string {
  const s = n.struct;
  const erp = ctx.table.templateType === CodegenTemplateType.MASTER_ERP;
  const subFields = erp
    ? ''
    : subs
        .map((si) => `\n  /** ${comment(si.sub.table.classComment)}（子表）：${si.sub.many ? '列表' : '一对一'}，保存时随主表一起写入。 */\n  @ApiProperty({ description: ${str(si.sub.table.classComment + (si.sub.many ? '列表' : ''))}, type: () => ${si.item}${si.sub.many ? ', isArray: true' : ''} })\n  @Field('any')\n  ${key(si.sub.fieldName)}!: unknown;\n`)
        .join('');
  const fields = n.save
    .map((c) => {
      const { kind, type } = dtoField(c);
      let rule = '';
      // SaveReqVO：非空且非主键时，字符串与集合 @NotEmpty，其余 @NotNull
      if (!c.column.nullable && !c.column.primaryKey) {
        const message = str(`${c.column.columnComment}不能为空`);
        if (c.collection) {
          rule = `, { message: ${message}, test: (value: unknown) => Array.isArray(value) && value.length > 0 }`;
        } else {
          rule = c.column.javaType === 'String' ? `, notEmpty(${message})` : `, notNull(${message})`;
        }
      }
      return `\n  /** ${comment(c.column.columnComment)} */\n  ${apiProperty(c)}\n  @Field(${str(kind)}${rule})\n  ${key(c.column.javaField)}!: ${type} | null;\n`;
    })
    .join('');
  const respFields = n.resp
    .map(([c, primary]) => `  /** ${comment(c.column.columnComment)} */\n  ${key(c.column.javaField)}: ${respField(c, primary, n).type};\n`)
    .join('');
  const respValues = n.resp.map(([c, primary]) => `    ${key(c.column.javaField)}: ${respField(c, primary, n).value},\n`).join('');
  const body = `/** ${comment(ctx.table.classComment)}新增/修改 Request VO。 */
export class ${s}SaveReqVO {
  @Field('long')
  ${key(n.pkField)}!: bigint | null;
${fields}${subFields}}

/** ${comment(ctx.table.classComment)} Response VO。 */
${respFields === '' ? `export type ${s}RespVO = Record<string, never>;` : `export interface ${s}RespVO {\n${respFields}}`}

export function ${s.charAt(0).toLowerCase()}${s.slice(1)}Resp(${respFields === '' ? '_row' : 'row'}: ${s}): ${s}RespVO {
  return {
${respValues}  };
}

${respSchemaConst(`${lowerFirst(s)}Resp`, `${s}RespVO`, n.resp, n)}${subs.map(subDtoSection).join('')}`;
  return (
    imports(body, [
      ['@nestjs/swagger', ['ApiProperty', 'type SchemaObject']],
      [`${FRAMEWORK}/common/exception/service-exception.js`, ['typeMismatch']],
      [`${FRAMEWORK}/common/util/date/local-date.js`, ['type LocalDate']],
      [`${FRAMEWORK}/web/binding/dto.js`, ['Field', 'notEmpty', 'notNull']],
      [`${FRAMEWORK}/web/json/json-decode.js`, ['coerceField', 'type DateTimeInput', 'JsonNumber', 'type JsonValue']],
      [`${FRAMEWORK}/web/openapi-response.js`, ['DATE_SCHEMA', 'LONG_SCHEMA', 'TIME_SCHEMA']],
      [`./${n.business}.repository.js`, [`type ${s}`]],
      ...subs.map((si): [string, string[]] => [`./${si.base}.repository.js`, [`type ${si.s}`]]),
    ]).replace(/^\n/, '') +
    '\n' +
    body
  );
}

/** 主表控制器里的子表接口（controller.vm 的子表段）：ERP 是分页与单条增删改查，其它是按关联字段取列表（一对多）或一条（一对一）。 */
function subRoutes(si: SubInfo, erp: boolean, route: RouteWriter): string {
  const { sub, name, item, resp, respVO, join } = si;
  const strike = sub.simpleClassNameStrikeCase;
  const joinName = sub.joinColumn.javaField;
  const joinStrike = sub.joinStrikeCase;
  const subComment = sub.table.classComment;
  const joinDoc = idDoc(joinName, sub.joinColumn.columnComment);
  const head = `
  // ==================== 子表（${comment(sub.table.classComment)}） ====================
`;
  if (!erp) {
    return sub.many
      ? `${head}
  @ApiResult(listSchema(${resp}Schema))
  ${joinDoc}
  ${route('GET', `/${strike}/list-by-${joinStrike}`, 'query', `获得${subComment}列表`)}
  async get${name}ListBy${join}(@Ctx() ctx: WebContext): Promise<CommonResult<${respVO}[]>> {
    const joinId = ctx.requiredLong(${str(joinName)});
    const ts = await ctx.tenantScope();
    return success((await this.service.get${name}ListBy${join}(ts, joinId)).map(${resp}));
  }
`
      : `${head}
  @ApiResult(${resp}Schema)
  ${joinDoc}
  ${route('GET', `/${strike}/get-by-${joinStrike}`, 'query', `获得${subComment}`)}
  async get${name}By${join}(@Ctx() ctx: WebContext): Promise<CommonResult<${respVO} | null>> {
    const joinId = ctx.requiredLong(${str(joinName)});
    const ts = await ctx.tenantScope();
    const row = await this.service.get${name}By${join}(ts, joinId);
    return success(row === null ? null : ${resp}(row));
  }
`;
  }
  return `${head}
  @ApiResult(pageSchema(${resp}Schema))
${PAGE_DOCS}  ${joinDoc}
  ${route('GET', `/${strike}/page`, 'query', `获得${subComment}分页`)}
  async get${name}Page(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<${respVO}>>> {
    const joinId = ctx.requiredLong(${str(joinName)});
    const query = ctx.query();
    const page = query.page(false);
    query.done();
    const ts = await ctx.tenantScope();
    const result = await this.service.get${name}Page(ts, page, joinId);
    return success({ list: result.list.map(${resp}), total: result.total });
  }

  @ApiResult(LONG_SCHEMA)
  @ApiBody({ type: ${item} })
  ${route('POST', `/${strike}/create`, 'create', `创建${subComment}`)}
  async create${name}(@Ctx() ctx: WebContext, @JsonBody(${item}) req: ${item}): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.service.create${name}(ts, ctx.client().operator, req));
  }

  @ApiResult({ type: 'boolean' })
  @ApiBody({ type: ${item} })
  ${route('PUT', `/${strike}/update`, 'update', `更新${subComment}`)}
  async update${name}(@Ctx() ctx: WebContext, @JsonBody(${item}) req: ${item}): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.service.update${name}(ts, ctx.client().operator, req);
    return success(true);
  }

  @ApiResult({ type: 'boolean' })
  ${idDoc('id', '编号')}
  ${route('DELETE', `/${strike}/delete`, 'delete', `删除${subComment}`)}
  async delete${name}(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.service.delete${name}(ts, ctx.client().operator, id);
    return success(true);
  }

  @ApiResult({ type: 'boolean' })
  ${idDoc('ids', '编号', true)}
  ${route('DELETE', `/${strike}/delete-list`, 'delete', `批量删除${subComment}`)}
  async delete${name}List(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.service.delete${name}List(ts, ctx.client().operator, ids.values);
    return success(true);
  }

  @ApiResult(${resp}Schema)
  ${idDoc('id', '编号')}
  ${route('GET', `/${strike}/get`, 'query', `获得${subComment}`)}
  async get${name}(@Ctx() ctx: WebContext): Promise<CommonResult<${respVO} | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const row = await this.service.get${name}(ts, id);
    return success(row === null ? null : ${resp}(row));
  }
`;
}

/** respVO.vm：按响应列的声明顺序写入，字段值取生成的响应对象。 */
function excelColumn(c: NodeColumn, primary: boolean, n: Names): string {
  const head = str(c.column.columnComment);
  const value = member('row', c.column.javaField);
  const type = respField(c, primary, n).type.split(' ')[0];
  if (c.collection && !c.fixed) {
    return c.column.dictType
      ? `multiDictColumn(${head}, ${str(c.column.dictType)}, (row) => ${value})`
      : `stringColumn(${head}, (row) => jsonArrayText(${value}))`;
  }
  if (c.column.dictType) {
    const key = type === 'Date' || type === 'LocalDate' ? `${value}?.toString()` : value;
    return `dictColumn(${head}, ${str(c.column.dictType)}, (row) => ${key})`;
  }
  let method = 'stringColumn';
  if (type === 'Date') method = 'dateTimeColumn';
  else if (type === 'LocalDate') method = 'dateColumn';
  else if (type === 'bigint') method = 'longColumn';
  else if (type === 'number') method = 'integerColumn';
  else if (type === 'boolean') method = 'booleanColumn';
  else if (c.column.javaType === 'LocalTime') method = 'timeColumn';
  return `${method}(${head}, (row) => ${value})`;
}

/** 写出一条路由的 @Route，并登记它的操作名（Java 的 @Operation）。 */
type RouteWriter = (method: string, path: string, op: string, summary: string) => string;

function controllerFile(ctx: GenContext, n: Names, subs: readonly SubInfo[]): string {
  const s = n.struct;
  const tree = ctx.treeParentColumn !== null;
  const erp = ctx.table.templateType === CodegenTemplateType.MASTER_ERP;
  const resp = `${s.charAt(0).toLowerCase()}${s.slice(1)}Resp`;
  const app = ctx.table.scene === CodegenScene.APP;
  const classComment = ctx.table.classComment;
  const summaries: string[] = [];
  const route: RouteWriter = (method, path, op, summary) => {
    summaries.push(`  [${str(method)}, ${str(path)}, ${str(summary)}, ${op === 'export' ? 'OperateType.EXPORT' : '-1'}],\n`);
    return app
      ? `@Route(${str(method)}, ${str(`/app-api${ctx.baseUrl}${path}`)}, AUTHENTICATED, { api: false })`
      : `@Route(${str(method)}, ${str(ctx.baseUrl + path)}, requirePermission(${str(`${ctx.permissionPrefix}:${op}`)}))`;
  };
  const queryDocs = `${tree ? '' : PAGE_DOCS}${n.page.map(queryDoc).join('')}`;
  const binds = n.page.map((c) => `      ${key(c.column.javaField)}: ${pageQuery(c).bind},\n`).join('');
  const columns = n.resp.map(([c, primary]) => `    ${excelColumn(c, primary, n)},\n`).join('');
  const basePath = str(`${app ? '/app-api' : '/admin-api'}${ctx.baseUrl}`);
  const moduleName = str(`${app ? '用户 App' : '管理后台'} - ${ctx.table.classComment}`);
  const controller = `${app ? '/** 用户 App 的接口：只要求登录（Java app 控制器不带 @PreAuthorize）。 */\n' : ''}@Controller()
export class ${s}Controller {
  constructor(
    @Inject(${s}Service) private readonly service: ${s}Service,
    @Inject(DictFrameworkUtils) private readonly dicts: DictFrameworkUtils,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  @ApiResult(LONG_SCHEMA)
  @ApiBody({ type: ${s}SaveReqVO })
  ${route('POST', '/create', 'create', `创建${classComment}`)}
  async create${s}(@Ctx() ctx: WebContext, @JsonBody(${s}SaveReqVO) req: ${s}SaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.service.create${s}(ts, ctx.client().operator, req));
  }

  @ApiResult({ type: 'boolean' })
  @ApiBody({ type: ${s}SaveReqVO })
  ${route('PUT', '/update', 'update', `更新${classComment}`)}
  async update${s}(@Ctx() ctx: WebContext, @JsonBody(${s}SaveReqVO) req: ${s}SaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.service.update${s}(ts, ctx.client().operator, req);
    return success(true);
  }

  @ApiResult({ type: 'boolean' })
  ${idDoc('id', '编号')}
  ${route('DELETE', '/delete', 'delete', `删除${classComment}`)}
  async delete${s}(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.service.delete${s}(ts, ctx.client().operator, id);
    return success(true);
  }

${
  tree
    ? ''
    : `  @ApiResult({ type: 'boolean' })
  ${idDoc('ids', '编号', true)}
  ${route('DELETE', '/delete-list', 'delete', `批量删除${classComment}`)}
  async delete${s}List(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.service.delete${s}List(ts, ctx.client().operator, ids.values);
    return success(true);
  }

`
}  @ApiResult(${resp}Schema)
  ${idDoc('id', '编号')}
  ${route('GET', '/get', 'query', `获得${classComment}`)}
  async get${s}(@Ctx() ctx: WebContext): Promise<CommonResult<${s}RespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const row = await this.service.get${s}(ts, id);
    return success(row === null ? null : ${resp}(row));
  }

  private bindQuery(ctx: WebContext): ${s}${tree ? 'List' : 'Page'}Query {
    const query = ctx.query();
    const req: ${s}${tree ? 'List' : 'Page'}Query = {
${tree ? '' : `      ${n.fixed.page}: query.page(true),\n`}${binds}    };
    query.done();
    return req;
  }

${
  tree
    ? `  @ApiResult(listSchema(${resp}Schema))
${queryDocs}  ${route('GET', '/list', 'query', `获得${classComment}列表`)}
  async get${s}List(@Ctx() ctx: WebContext): Promise<CommonResult<${s}RespVO[]>> {
    const req = this.bindQuery(ctx);
    const list = await this.service.get${s}List(await ctx.tenantScope(), req);
    return success(list.map(${resp}));
  }`
    : `  @ApiResult(pageSchema(${resp}Schema))
${queryDocs}  ${route('GET', '/page', 'query', `获得${classComment}分页`)}
  async get${s}Page(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<${s}RespVO>>> {
    const req = this.bindQuery(ctx);
    const result = await this.service.get${s}Page(await ctx.tenantScope(), req);
    return success({ list: result.list.map(${resp}), total: result.total });
  }`
}

${queryDocs}  ${route('GET', '/export-excel', 'export', `导出${classComment} Excel`)}
  async export${s}Excel(@Ctx() ctx: WebContext, @Res() response: Response): Promise<void> {
    const req = this.bindQuery(ctx);
    const ts = await ctx.tenantScope();
${tree ? `    const rows = await this.service.get${s}List(ts, req);` : `    const page = { ...req.${n.fixed.page}, pageSize: PAGE_SIZE_NONE };
    const { list: rows } = await this.service.get${s}Page(ts, { ...req, ${n.fixed.page}: page });`}
    sendExcel(response, await exportExcel(EXCEL, rows.map(${resp}), { dicts: this.dicts.session(), clock: this.clock }));
  }
${subs.map((si) => subRoutes(si, erp, route)).join('')}}
`;
  const body = `const EXCEL: ExcelSheetDef<${s}RespVO> = {
  fileName: ${str(ctx.table.classComment + '.xls')},
  sheetName: '数据',
  columns: [
${columns}  ],
};

/** 各接口的操作名（@Operation）与操作类型（-1 按 HTTP 方法推断），用于访问日志和接口文档。 */
const ROUTES: ReadonlyArray<readonly [string, string, string, number]> = [
${summaries.join('')}];
for (const [method, path, name, operateType] of ROUTES) {
  registerRouteMeta(method, ${basePath} + path, { module: ${moduleName}, name, operateType });
}

${controller}`;
  return (
    imports(body, [
      ['@nestjs/common', ['Controller', 'Inject', 'Res']],
      ['@nestjs/swagger', ['ApiBody', 'ApiQuery']],
      ['express', ['type Response']],
      [`${FRAMEWORK}/apilog/routes.js`, ['registerRouteMeta']],
      [`${FRAMEWORK}/apilog/enums/operate-type.js`, ['OperateType']],
      [`${FRAMEWORK}/common/pojo/page-param.js`, ['PAGE_SIZE_NONE']],
      [`${FRAMEWORK}/db/zone-clock.js`, ['ZoneClock']],
      [`${FRAMEWORK}/db/columns.js`, ['jsonArrayText']],
      [`${FRAMEWORK}/dict/dict-framework-utils.js`, ['DictFrameworkUtils']],
      [`${FRAMEWORK}/excel/excel-column.js`, [
        'type ExcelSheetDef', 'booleanColumn', 'dateColumn', 'dateTimeColumn', 'dictColumn', 'integerColumn',
        'longColumn', 'multiDictColumn', 'stringColumn', 'timeColumn',
      ]],
      [`${FRAMEWORK}/excel/excel-response.js`, ['sendExcel']],
      [`${FRAMEWORK}/excel/excel-writer.js`, ['exportExcel']],
      [`${FRAMEWORK}/common/pojo/common-result.js`, ['type CommonResult', 'success']],
      [`${FRAMEWORK}/common/pojo/page-result.js`, ['type PageResult']],
      [`${FRAMEWORK}/web/binding/request-body.js`, ['JsonBody']],
      [`${FRAMEWORK}/web/binding/request-params.js`, ['PAGE_REQ_VO_ANNOTATIONS', 'SCHEMA_THEN_DATE_TIME_FORMAT']],
      [`${FRAMEWORK}/web/openapi-response.js`, ['ApiResult', 'listSchema', 'LONG_SCHEMA', 'pageSchema']],
      [`${FRAMEWORK}/web/route.js`, ['AUTHENTICATED', 'requirePermission', 'Route']],
      [`${FRAMEWORK}/web/web-context.js`, ['Ctx', 'type WebContext']],
      [
        `./${n.business}.dto.js`,
        [
          resp, `${resp}Schema`, `type ${s}RespVO`, `${s}SaveReqVO`,
          ...subs.flatMap((si) => [si.resp, `${si.resp}Schema`, `type ${si.respVO}`, si.item]),
        ],
      ],
      [`./${n.business}.repository.js`, [`type ${s}ListQuery`, `type ${s}PageQuery`]],
      [`./${n.business}.service.js`, [`${s}Service`]],
    ]) +
    '\n' +
    body
  );
}

function moduleFile(ctx: GenContext, n: Names, subs: readonly SubInfo[]): string {
  const s = n.struct;
  const subImports = subs.map((si) => `import { ${si.s}Repository } from './${si.base}.repository.js';\n`).join('');
  const subProviders = subs.map((si) => `${si.s}Repository, `).join('');
  // 同 Java 照常生成（DO 里重复声明同名属性，编译不过）：生成物同样编译不过，这里写明原因，不略过任何一列
  const duplicates = n.duplicates
    .map(([field, columnNames]) => `\n *\n * 注意：属性名 ${comment(field)} 重复（字段 ${comment(columnNames.join('、'))}），一个 JSON 键带不了两个值，生成物不能通过编译，请调整字段的 Java 属性名。`)
    .join('');
  return `/**
 * ${comment(ctx.table.classComment)}（${comment(ctx.table.tableName)}）的装配，由代码生成器生成。
 *
 * 接入：在 app.module 的 imports 里加上 ${s}Module${ctx.table.scene === CodegenScene.APP ? '（用户 App 的接口需要会员登录）' : ''}；把 ${n.business}.error-code.ts 的错误码移到本模块的
 * error-code.ts 并补充编号；在启动检查的表与列（schema.ts）里加上 ${comment(ctx.table.tableName)}。${duplicates}
 */
import { Module } from '@nestjs/common';

import { ${s}Controller } from './${n.business}.controller.js';
${subImports}import { ${s}Repository } from './${n.business}.repository.js';
import { ${s}Service } from './${n.business}.service.js';

@Module({
  controllers: [${s}Controller],
  providers: [${s}Repository, ${subProviders}${s}Service],
})
export class ${s}Module {}
`;
}

function errorCodeFile(ctx: GenContext, n: Names, subs: readonly SubInfo[]): string {
  const upper = n.errorCode.replace(/_NOT_EXISTS$/, '');
  const code = (name: string, msg: string): string => `  ${name}: { code: 1_000_000_000 /* TODO 补充编号 */, msg: ${str(msg)} },\n`;
  const classComment = ctx.table.classComment;
  // errorcode.vm：树表的 5 个错误码；ERP 主子表每张子表的 _NOT_EXISTS，一对一再加 _EXISTS
  const tree =
    ctx.treeNameColumn === null
      ? ''
      : code(`${upper}_EXITS_CHILDREN`, `存在存在子${classComment}，无法删除`) +
        code(`${upper}_PARENT_NOT_EXITS`, `父级${classComment}不存在`) +
        code(`${upper}_PARENT_ERROR`, `不能设置自己为父${classComment}`) +
        code(`${upper}_${toUnderlineCase(ctx.treeNameColumn.javaField).toUpperCase()}_DUPLICATE`, `已经存在该${ctx.treeNameColumn.columnComment}的${classComment}`) +
        code(`${upper}_PARENT_IS_CHILD`, `不能设置自己的子${ctx.table.className}为父${ctx.table.className}`);
  const erpSubs =
    ctx.table.templateType === CodegenTemplateType.MASTER_ERP
      ? subs
          .map((si) => {
            const subUpper = si.n.errorCode.replace(/_NOT_EXISTS$/, '');
            return code(`${subUpper}_NOT_EXISTS`, `${si.sub.table.classComment}不存在`) + (si.sub.many ? '' : code(`${subUpper}_EXISTS`, `${si.sub.table.classComment}已存在`));
          })
          .join('')
      : '';
  return `/**
 * TODO 待办：请把下面的错误码移到本模块的 error-code.ts（对应 Java ErrorCodeConstants），并给「TODO 补充编号」设置错误码编号！！！
 */
import type { ErrorCode } from '${FRAMEWORK}/common/exception/service-exception.js';

export const ErrorCodes = {
  // ========== ${comment(ctx.table.classComment)} TODO 补充编号 ==========
  ${n.errorCode}: { code: 1_000_000_000 /* TODO 补充编号 */, msg: ${str(`${ctx.table.classComment}不存在`)} },
${tree}${erpSubs}} as const satisfies Record<string, ErrorCode>;
`;
}

/**
 * 后端文件：repository、service、dto、controller、module、错误码；主子表每张子表再加一个 repository（子表的增删改查都在主表的
 * service、controller 里，同 Java 的主子表控制器）。
 */
export function nodeFiles(ctx: GenContext): GenFile[] {
  const n = namesOf(ctx);
  const dir = `nodejs/src/${ctx.table.moduleName}/${n.business}/${n.business}`;
  const subs = subInfos(ctx);
  const erp = ctx.table.templateType === CodegenTemplateType.MASTER_ERP;
  const role: RepoRole =
    ctx.treeParentColumn !== null && ctx.treeNameColumn !== null ? { kind: 'tree', parent: ctx.treeParentColumn, name: ctx.treeNameColumn } : { kind: 'plain' };
  return [
    { path: `${dir}.repository.ts`, code: repositoryFile(ctx, n, role) },
    ...subs.map((si) => ({
      path: `nodejs/src/${ctx.table.moduleName}/${n.business}/${si.base}.repository.ts`,
      code: repositoryFile(si.ctx, si.n, { kind: 'sub', sub: si.sub, erp }),
    })),
    { path: `${dir}.service.ts`, code: serviceFile(ctx, n, subs) },
    { path: `${dir}.dto.ts`, code: dtoFile(ctx, n, subs) },
    { path: `${dir}.controller.ts`, code: controllerFile(ctx, n, subs) },
    { path: `${dir}.module.ts`, code: moduleFile(ctx, n, subs) },
    { path: `${dir}.error-code.ts`, code: errorCodeFile(ctx, n, subs) },
  ];
}
