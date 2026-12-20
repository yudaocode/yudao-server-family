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
import type { GenColumn, GenContext, GenFile } from '../engine/engine.js';
import { toUnderlineCase, upperFirst } from '../meta/naming.js';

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
function toColumnValue(c: NodeColumn): string {
  const value = member('req', c.column.javaField);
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

function repositoryFile(ctx: GenContext, n: Names): string {
  const s = n.struct;
  const f = n.fixed;
  const columns = [n.pkColumn, ...n.model.map((c) => c.column.columnName), 'tenant_id', 'creator', 'create_time', 'updater', 'update_time', 'deleted'];
  const pageFields = n.page.map((c) => `  ${key(c.column.javaField)}: ${pageQuery(c).type};\n`).join('');
  const conditions = n.page
    .map((c) => pageQuery(c).condition)
    .filter((condition) => condition !== '')
    .map((condition) => `        ${condition}\n`)
    .join('');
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

/** ${comment(ctx.table.classComment)}分页查询条件。 */
export interface ${s}PageQuery {
  ${f.page}: PageParam;
${pageFields}}

@Injectable()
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

  /** 分页，按编号倒序。 */
  selectPage(manager: EntityManager, clock: ZoneClock, ts: TenantScope, req: ${s}PageQuery): Promise<PageResult<${s}>> {
    return selectPage(
      () => {
        const query = this.select(manager, ts);
${conditions}        return query;
      },
      selectColumnsAs(manager, 't', COLUMNS),
      [[${sqlColumn(n.pkColumn)}, 'DESC']],
      req.${f.page},
      (row) => to${s}(row, clock),
    );
  }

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

function serviceFile(ctx: GenContext, n: Names): string {
  const s = n.struct;
  const pk = member('req', n.pkField);
  const setValues = n.save.map((c) => `    setIfNotNull(values, ${str(c.column.columnName)}, ${toColumnValue(c)});\n`).join('');
  const body = `@Injectable()
export class ${s}Service {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(${s}Repository) private readonly repository: ${s}Repository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** 创建${comment(ctx.table.classComment)}：请求里的编号非 null、非 0 时照写；null 字段不写（取列默认值）。 */
  async create${s}(ts: TenantScope, operator: bigint | null, req: ${s}SaveReqVO): Promise<bigint> {
    const values: Record<string, unknown> = { tenant_id: ts.insertId(), ...insertAudit(this.clock.format(new Date()), operator) };
    if (${pk} !== null && ${pk} !== 0n) {
      values[${str(n.pkColumn)}] = ${pk};
    }
${setValues}    return insertedId(${pk}, await this.repository.insert(this.manager, values));
  }

  /** 更新${comment(ctx.table.classComment)}：只写非 null 的字段。 */
  async update${s}(ts: TenantScope, operator: bigint | null, req: ${s}SaveReqVO): Promise<void> {
    const id = await this.validate${s}Exists(ts, ${pk});
    const values: Record<string, unknown> = { ...updateAudit(this.clock.format(new Date()), operator) };
${setValues}    await this.repository.updateById(this.manager, ts, id, values);
  }

  /** 删除${comment(ctx.table.classComment)}。 */
  async delete${s}(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
    await this.validate${s}Exists(ts, id);
    await this.repository.deleteByIds(this.manager, ts, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** 批量删除${comment(ctx.table.classComment)}：不校验是否存在，空集合什么都不做。 */
  async delete${s}List(ts: TenantScope, operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.repository.deleteByIds(this.manager, ts, ids, updateAudit(this.clock.format(new Date()), operator));
  }

  /** 获得${comment(ctx.table.classComment)}。 */
  get${s}(ts: TenantScope, id: bigint): Promise<${s} | null> {
    return this.repository.selectById(this.manager, this.clock, ts, id);
  }

  /** 获得${comment(ctx.table.classComment)}分页，按编号倒序。 */
  get${s}Page(ts: TenantScope, req: ${s}PageQuery): Promise<PageResult<${s}>> {
    return this.repository.selectPage(this.manager, this.clock, ts, req);
  }

  private async validate${s}Exists(ts: TenantScope, id: bigint | null): Promise<bigint> {
    if (id === null || (await this.get${s}(ts, id)) === null) {
      throw exception(ErrorCodes.${n.errorCode});
    }
    return id;
  }
}
`;
  return (
    `/**\n * ${comment(ctx.table.classComment)} Service，由代码生成器生成。\n */\n` +
    imports(body, [
      ['@nestjs/common', ['Inject', 'Injectable']],
      ['typeorm', ['DataSource', 'type EntityManager']],
      [`${FRAMEWORK}/db/columns.js`, ['insertAudit', 'insertedId', 'jsonArrayText', 'setIfNotNull', 'updateAudit']],
      [`${FRAMEWORK}/db/zone-clock.js`, ['ZoneClock']],
      [`${FRAMEWORK}/common/exception/service-exception.js`, ['exception']],
      [`${FRAMEWORK}/common/pojo/page-result.js`, ['type PageResult']],
      [`${FRAMEWORK}/tenant/tenant-scope.js`, ['type TenantScope']],
      [`${FRAMEWORK}/web/json/json-decode.js`, ['localDateTimeText']],
      [`./${n.business}.dto.js`, [`type ${s}SaveReqVO`]],
      [`./${n.business}.error-code.js`, ['ErrorCodes']],
      [`./${n.business}.repository.js`, [`type ${s}`, `type ${s}PageQuery`, `${s}Repository`]],
    ]) +
    '\n' +
    body
  );
}

function dtoFile(ctx: GenContext, n: Names): string {
  const s = n.struct;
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
      return `\n  /** ${comment(c.column.columnComment)} */\n  @Field(${str(kind)}${rule})\n  ${key(c.column.javaField)}!: ${type} | null;\n`;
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
${fields}}

/** ${comment(ctx.table.classComment)} Response VO。 */
${respFields === '' ? `export type ${s}RespVO = Record<string, never>;` : `export interface ${s}RespVO {\n${respFields}}`}

export function ${s.charAt(0).toLowerCase()}${s.slice(1)}Resp(${respFields === '' ? '_row' : 'row'}: ${s}): ${s}RespVO {
  return {
${respValues}  };
}
`;
  return (
    imports(body, [
      [`${FRAMEWORK}/common/util/date/local-date.js`, ['type LocalDate']],
      [`${FRAMEWORK}/web/binding/dto.js`, ['Field', 'notEmpty', 'notNull']],
      [`${FRAMEWORK}/web/json/json-decode.js`, ['type DateTimeInput']],
      [`./${n.business}.repository.js`, [`type ${s}`]],
    ]).replace(/^\n/, '') +
    '\n' +
    body
  );
}

function controllerFile(ctx: GenContext, n: Names): string {
  const s = n.struct;
  const resp = `${s.charAt(0).toLowerCase()}${s.slice(1)}Resp`;
  const app = ctx.table.scene === CodegenScene.APP;
  const route = (method: string, path: string, op: string): string =>
    app
      ? `@Route(${str(method)}, ${str(`/app-api${ctx.baseUrl}${path}`)}, AUTHENTICATED, { api: false })`
      : `@Route(${str(method)}, ${str(ctx.baseUrl + path)}, requirePermission(${str(`${ctx.permissionPrefix}:${op}`)}))`;
  const binds = n.page.map((c) => `      ${key(c.column.javaField)}: ${pageQuery(c).bind},\n`).join('');
  const body = `${app ? '/** 用户 App 的接口：只要求登录（Java app 控制器不带 @PreAuthorize）。 */\n' : ''}@Controller()
export class ${s}Controller {
  constructor(@Inject(${s}Service) private readonly service: ${s}Service) {}

  ${route('POST', '/create', 'create')}
  async create${s}(@Ctx() ctx: WebContext, @JsonBody(${s}SaveReqVO) req: ${s}SaveReqVO): Promise<CommonResult<bigint>> {
    const ts = await ctx.tenantScope();
    return success(await this.service.create${s}(ts, ctx.client().operator, req));
  }

  ${route('PUT', '/update', 'update')}
  async update${s}(@Ctx() ctx: WebContext, @JsonBody(${s}SaveReqVO) req: ${s}SaveReqVO): Promise<CommonResult<boolean>> {
    const ts = await ctx.tenantScope();
    await this.service.update${s}(ts, ctx.client().operator, req);
    return success(true);
  }

  ${route('DELETE', '/delete', 'delete')}
  async delete${s}(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    await this.service.delete${s}(ts, ctx.client().operator, id);
    return success(true);
  }

  ${route('DELETE', '/delete-list', 'delete')}
  async delete${s}List(@Ctx() ctx: WebContext): Promise<CommonResult<boolean>> {
    const ids = ctx.requiredLongList('ids');
    const ts = await ctx.tenantScope();
    await this.service.delete${s}List(ts, ctx.client().operator, ids.values);
    return success(true);
  }

  ${route('GET', '/get', 'query')}
  async get${s}(@Ctx() ctx: WebContext): Promise<CommonResult<${s}RespVO | null>> {
    const id = ctx.requiredLong('id');
    const ts = await ctx.tenantScope();
    const row = await this.service.get${s}(ts, id);
    return success(row === null ? null : ${resp}(row));
  }

  ${route('GET', '/page', 'query')}
  async get${s}Page(@Ctx() ctx: WebContext): Promise<CommonResult<PageResult<${s}RespVO>>> {
    const query = ctx.query();
    const req: ${s}PageQuery = {
      ${n.fixed.page}: query.page(true),
${binds}    };
    query.done();
    const ts = await ctx.tenantScope();
    const result = await this.service.get${s}Page(ts, req);
    return success({ list: result.list.map(${resp}), total: result.total });
  }
}
`;
  return (
    `/** 导出 Excel（/export-excel）在 Excel 阶段补充。 */\n` +
    imports(body, [
      ['@nestjs/common', ['Controller', 'Inject']],
      [`${FRAMEWORK}/common/pojo/common-result.js`, ['type CommonResult', 'success']],
      [`${FRAMEWORK}/common/pojo/page-result.js`, ['type PageResult']],
      [`${FRAMEWORK}/web/binding/request-body.js`, ['JsonBody']],
      [`${FRAMEWORK}/web/binding/request-params.js`, ['PAGE_REQ_VO_ANNOTATIONS', 'SCHEMA_THEN_DATE_TIME_FORMAT']],
      [`${FRAMEWORK}/web/route.js`, ['AUTHENTICATED', 'requirePermission', 'Route']],
      [`${FRAMEWORK}/web/web-context.js`, ['Ctx', 'type WebContext']],
      [`./${n.business}.dto.js`, [resp, `type ${s}RespVO`, `${s}SaveReqVO`]],
      [`./${n.business}.repository.js`, [`type ${s}PageQuery`]],
      [`./${n.business}.service.js`, [`${s}Service`]],
    ]) +
    '\n' +
    body
  );
}

function moduleFile(ctx: GenContext, n: Names): string {
  const s = n.struct;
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
import { ${s}Repository } from './${n.business}.repository.js';
import { ${s}Service } from './${n.business}.service.js';

@Module({
  controllers: [${s}Controller],
  providers: [${s}Repository, ${s}Service],
})
export class ${s}Module {}
`;
}

function errorCodeFile(ctx: GenContext, n: Names): string {
  return `/**
 * TODO 待办：请把下面的错误码移到本模块的 error-code.ts（对应 Java ErrorCodeConstants），并给「TODO 补充编号」设置错误码编号！！！
 */
import type { ErrorCode } from '${FRAMEWORK}/common/exception/service-exception.js';

export const ErrorCodes = {
  // ========== ${comment(ctx.table.classComment)} TODO 补充编号 ==========
  ${n.errorCode}: { code: 1_000_000_000 /* TODO 补充编号 */, msg: ${str(`${ctx.table.classComment}不存在`)} },
} as const satisfies Record<string, ErrorCode>;
`;
}

/** 后端文件：repository、service、dto、controller、module、错误码。 */
export function nodeFiles(ctx: GenContext): GenFile[] {
  const n = namesOf(ctx);
  const dir = `nodejs/src/${ctx.table.moduleName}/${n.business}/${n.business}`;
  return [
    { path: `${dir}.repository.ts`, code: repositoryFile(ctx, n) },
    { path: `${dir}.service.ts`, code: serviceFile(ctx, n) },
    { path: `${dir}.dto.ts`, code: dtoFile(ctx, n) },
    { path: `${dir}.controller.ts`, code: controllerFile(ctx, n) },
    { path: `${dir}.module.ts`, code: moduleFile(ctx, n) },
    { path: `${dir}.error-code.ts`, code: errorCodeFile(ctx, n) },
  ];
}
