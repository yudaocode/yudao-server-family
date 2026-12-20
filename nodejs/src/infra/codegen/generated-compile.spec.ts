import { execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { afterAll, describe, expect, it } from 'vitest';

import { execute, type GenColumnInput, type GenFile, type GenTableInput } from './engine/engine.js';
import { UnrepresentableFieldError } from './templates/templates-node.js';

interface FixtureCase {
  name: string;
  dbType?: string;
  table: Omit<GenTableInput, 'parentMenuId'> & { parentMenuId: number | null };
  columns: GenColumnInput[];
}

const NODE_ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const CHECK_NAME = `zz-codegen-check-${randomBytes(4).toString('hex')}`;
const CHECK_DIR = join(NODE_ROOT, 'src', CHECK_NAME);
const TSCONFIG = join(NODE_ROOT, `tsconfig.${CHECK_NAME}.json`);

function fixtures(): FixtureCase[] {
  const read = (name: string): { cases: unknown[] } =>
    JSON.parse(readFileSync(new URL(`./testdata/${name}`, import.meta.url), 'utf8')) as { cases: unknown[] };
  const errors = new Set((read('golden.json').cases as Array<{ case: string; error?: boolean }>).filter((c) => c.error).map((c) => c.case));
  return (read('fixtures.json').cases as FixtureCase[]).filter((c) => !errors.has(c.name));
}

/** 不是合法标识符的属性名、类名与列名（导入后未经修改校验的表定义）。 */
function oddCase(base: FixtureCase): FixtureCase {
  const column = (javaField: string, columnName: string, javaType: string, htmlType: string, condition: string): GenColumnInput => ({
    columnName,
    columnComment: `奇怪的 */ 注释 '引号' \\ 反斜杠`,
    javaType,
    javaField,
    dictType: '',
    htmlType,
    listOperationCondition: condition,
    primaryKey: false,
    nullable: false,
    createOperation: true,
    updateOperation: true,
    listOperation: true,
    listOperationResult: true,
  });
  return {
    name: 'odd',
    table: { ...base.table, className: '9奇怪', classComment: "奇怪'的\n表" },
    columns: [
      ...base.columns,
      column('user-name', 'user-name', 'String', 'input', 'LIKE'),
      column('中文', '中文', 'Long', 'checkbox', '!='),
      column('class', 'class', 'Integer', 'checkbox', '='),
      column('labels', 'labels', 'String', 'checkbox', '='),
      column('birth', 'birth', 'LocalDate', 'datetime', 'BETWEEN'),
      column('hired', 'hired', 'LocalDate', 'datetime', '='),
      column('until', 'until', 'LocalDate', 'datetime', '<='),
      column('seen', 'seen', 'LocalDateTime', 'datetime', '>='),
      column('dayLike', 'day_like', 'LocalDate', 'datetime', 'LIKE'),
      column('seenLike', 'seen_like', 'LocalDateTime', 'datetime', 'LIKE'),
      column('amount', 'amount', 'BigDecimal', 'input', '>='),
      column('active', 'active', 'Boolean', 'radio', '='),
      // 属性名只差大小写是两个属性；`_1`、`$price` 是合法标识符
      column('priceTag', 'v_small', 'String', 'input', '='),
      column('PriceTag', 'v_cap', 'String', 'input', '='),
      column('_1', 'v_one', 'Integer', 'input', '='),
      column('$price', 'v_dollar', 'BigDecimal', 'input', '='),
    ],
  };
}

function aliasColumn(javaField: string, columnName: string, listOperation = true): GenColumnInput {
  return {
    columnName,
    columnComment: columnName,
    javaType: 'String',
    javaField,
    dictType: '',
    htmlType: 'input',
    listOperationCondition: '=',
    primaryKey: false,
    nullable: true,
    createOperation: true,
    updateOperation: true,
    listOperation,
    listOperationResult: true,
  };
}

afterAll(() => {
  rmSync(CHECK_DIR, { recursive: true, force: true });
  rmSync(TSCONFIG, { force: true });
});

describe('生成的 TypeScript 后端代码', () => {
  it('DATE（LocalDate）与 DATETIME（LocalDateTime）分开：DATE 读写 yyyy-MM-dd、响应 [年, 月, 日]，不经服务端时区', () => {
    const base = fixtures()[0]!;
    const odd = oddCase(base);
    const table: GenTableInput = { ...odd.table, parentMenuId: odd.table.parentMenuId === null ? null : BigInt(odd.table.parentMenuId) };
    const files = new Map(execute('MYSQL', table, odd.columns).map((file) => [file.path.split('.').slice(-2).join('.'), file.code]));
    const repository = files.get('repository.ts') ?? '';
    expect(repository).toContain('  birth: LocalDate | null;');
    expect(repository).toContain('    birth: nullableOf(row.birth, toLocalDate),');
    expect(repository).toContain('  birth: DateRange;');
    expect(repository).not.toContain('00:00:00');
    // DATETIME 的 create_time 仍按服务端时区换算
    expect(repository).toContain('createTime: clock.parse(String(row.create_time)),');
    const dto = files.get('dto.ts') ?? '';
    expect(dto).toContain(`@Field('localDate', notNull(`);
    expect(dto).toContain('  birth!: LocalDate | null;');
    expect(dto).toContain('  birth: LocalDate | null;');
    expect(files.get('service.ts')).toContain(`setIfNotNull(values, 'birth', req.birth === null ? null : req.birth.toString());`);
    expect(files.get('controller.ts')).toContain(`birth: query.dateRange('birth'),`);
    // 非 BETWEEN 的 DATE 条件：pageReqVO.vm 的 LocalDate 只带 @Schema（不带 @DateTimeFormat），只认 yyyy-MM-dd；类型错误文案带 @Schema 全名
    expect(repository).toContain('  hired: string | null;');
    expect(repository).toContain("eqIfPresent(query, qualifiedColumn(manager, 't', 'hired'), req.hired);");
    expect(repository).toContain("compareIfPresent(query, qualifiedColumn(manager, 't', 'until'), '<=', req.until);");
    expect(files.get('controller.ts')).toContain(`hired: query.localDate('hired', PAGE_REQ_VO_ANNOTATIONS),`);
    expect(files.get('controller.ts')).toContain(`until: query.localDate('until', PAGE_REQ_VO_ANNOTATIONS),`);
    // 非 BETWEEN 的 datetime 条件：只带 @Schema 的 LocalDateTime，只认 ISO 的 T 写法，按本地时间文本比较
    expect(repository).toContain('  seen: string | null;');
    expect(repository).toContain("compareIfPresent(query, qualifiedColumn(manager, 't', 'seen'), '>=', req.seen);");
    expect(files.get('controller.ts')).toContain(`seen: query.localDateTime('seen', PAGE_REQ_VO_ANNOTATIONS),`);
    // LIKE 同样是标量 java.time 类型（pageReqVO.vm 只有 BETWEEN 生成数组）：绑定同上，条件由 Node 按方言格式化列后比较
    expect(repository).toContain('  dayLike: string | null;');
    expect(repository).toContain("localDateLikeIfPresent(query, qualifiedColumn(manager, 't', 'day_like'), req.dayLike);");
    expect(files.get('controller.ts')).toContain(`dayLike: query.localDate('dayLike', PAGE_REQ_VO_ANNOTATIONS),`);
    expect(repository).toContain('  seenLike: string | null;');
    expect(repository).toContain("localDateTimeLikeIfPresent(query, qualifiedColumn(manager, 't', 'seen_like'), req.seenLike);");
    expect(files.get('controller.ts')).toContain(`seenLike: query.localDateTime('seenLike', PAGE_REQ_VO_ANNOTATIONS),`);
    // 字符串列的 LIKE 不变
    expect(repository).toContain("likeIfPresent(query, qualifiedColumn(manager, 't', 'user-name'),");
    // 列名在运行时按方言加引号（MySQL 反引号、PostgreSQL 双引号），生成物里不再写死反引号
    expect(repository).not.toContain('`user-name`');
    expect(repository).toContain(".select(selectColumnsAs(manager, 't', COLUMNS))");
    expect(repository).toContain("[[qualifiedColumn(manager, 't', 'id'), 'DESC']],");
    expect(repository).toContain('query.andWhere(`${quoteIdentifier(manager, \'id\')} = :id`, { id: sqlValue(id) })');
    expect(repository).toContain('query.andWhere(`${quoteIdentifier(manager, \'id\')} IN (:...ids)`, { ids: sqlValue(ids) })');
    // 只差大小写的两个属性各自对应自己的列
    expect(repository).toContain('    priceTag: toStringOrNull(row.v_small),');
    expect(repository).toContain('    PriceTag: toStringOrNull(row.v_cap),');
    expect(repository).toContain("'v_small', 'v_cap', 'v_one', 'v_dollar'");
    const service = files.get('service.ts') ?? '';
    expect(service).toContain("setIfNotNull(values, 'v_small', req.priceTag);");
    expect(service).toContain("setIfNotNull(values, 'v_cap', req.PriceTag);");
    expect(service).toContain("setIfNotNull(values, 'v_one', req._1);");
    expect(service).toContain("setIfNotNull(values, 'v_dollar', req.$price);");
    expect(dto).toContain('  priceTag!: string | null;');
    expect(dto).toContain('  PriceTag!: string | null;');
    expect(dto).toContain('    priceTag: row.priceTag,');
    expect(dto).toContain('    PriceTag: row.PriceTag,');
  });

  it('表示不了的属性名在生成时报错，不略过任何一列', () => {
    const base = fixtures()[0]!;
    const table: GenTableInput = { ...base.table, parentMenuId: null };
    const generate = (...extra: GenColumnInput[]): GenFile[] => execute('MYSQL', table, [...base.columns, ...extra]);
    // 两列的属性名完全相同：一个 JSON 键带不了两个值（修订前略过第二列，创建、修改报成功而该列一直为 NULL）
    expect(() => generate(aliasColumn('sharedPrice', 'v_first'), aliasColumn('sharedPrice', 'v_second'))).toThrow(
      new UnrepresentableFieldError('sharedPrice', ['v_first', 'v_second'], '重复'),
    );
    expect(() => generate(aliasColumn('sharedPrice', 'v_first'), aliasColumn('sharedPrice', 'v_second'))).toThrow(
      '属性名(sharedPrice)重复（字段 v_first、v_second），NestJS 生成物无法分别读写，请调整字段的 Java 属性名',
    );
    // 与主键同名的普通列（有主键时模型的 id 是主键）、BaseDO 字段重复
    expect(() => generate(aliasColumn('id', 'v_id'))).toThrow('属性名(id)重复（字段 id、v_id）');
    expect(() => generate(aliasColumn('createTime', 'v_created'))).toThrow('属性名(createTime)重复（字段 create_time、v_created）');
    const keyed = base.columns.map((column) => (column.primaryKey ? { ...column, javaField: 'uid' } : column));
    expect(() => execute('MYSQL', table, [...keyed, aliasColumn('id', 'v_id')])).toThrow('属性名(id)与生成的主键属性重名（字段 v_id）');
    // 查询条件里的 page 是分页参数；不进查询条件时照常生成
    expect(() => generate(aliasColumn('page', 'v_page'))).toThrow('属性名(page)与生成的分页参数重名（字段 v_page）');
    expect(generate(aliasColumn('page', 'v_page', false)).length).toBe(10);
    // 只差大小写照常生成
    expect(generate(aliasColumn('priceTag', 'v_small'), aliasColumn('PriceTag', 'v_cap')).length).toBe(10);
  });

  // 每个夹具生成的代码写到 src 下的临时目录（相对路径引用 framework），经 tsc 与 ESLint 检查，结束后删除
  it('能通过 tsc 与 ESLint', () => {
    const cases = fixtures();
    cases.push(oddCase(cases[0]!));
    let count = 0;
    cases.forEach((c, index) => {
      const table: GenTableInput = { ...c.table, parentMenuId: c.table.parentMenuId === null ? null : BigInt(c.table.parentMenuId) };
      for (const file of execute(c.dbType ?? 'MYSQL', table, c.columns)) {
        if (!file.path.startsWith('nodejs/src/')) {
          continue;
        }
        const target = join(CHECK_DIR, `c${String(index).padStart(2, '0')}`, file.path.split('/').slice(-2).join('/'));
        mkdirSync(dirname(target), { recursive: true });
        writeFileSync(target, file.code.replaceAll("from '../../framework/", "from '../../../framework/"));
        count++;
      }
    });
    expect(count).toBeGreaterThanOrEqual(6 * 50);
    writeFileSync(TSCONFIG, JSON.stringify({ extends: './tsconfig.json', include: [`src/${CHECK_NAME}`] }));
    const run = (bin: string, args: string[]): string => {
      try {
        return execFileSync(join(NODE_ROOT, 'node_modules', '.bin', bin), args, { cwd: NODE_ROOT, encoding: 'utf8', stdio: 'pipe' });
      } catch (error) {
        const failure = error as { stdout?: string; stderr?: string };
        throw new Error(`${bin} 失败：\n${failure.stdout ?? ''}${failure.stderr ?? ''}`.slice(0, 20_000), { cause: error });
      }
    };
    run('tsc', ['-p', TSCONFIG, '--noEmit']);
    run('eslint', ['--max-warnings', '0', `src/${CHECK_NAME}`]);
  }, 300_000);
});
