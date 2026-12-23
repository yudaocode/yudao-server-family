import 'reflect-metadata';

import { execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { Module, type Type } from '@nestjs/common';
import { NestFactory } from '@nestjs/core';
import { ExpressAdapter } from '@nestjs/platform-express';
import type { OpenAPIObject, SchemaObject } from '@nestjs/swagger';
import express from 'express';
import { afterAll, describe, expect, it } from 'vitest';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { JsonNumber } from '../../framework/web/json/json-decode.js';
import { registerOpenAPI } from '../../framework/web/openapi.js';
import { execute, type GenColumnInput, type GenFile, type GenSubInput, type GenTableInput } from './engine/engine.js';

type OperationObject = NonNullable<OpenAPIObject['paths'][string]['get']>;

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

/**
 * 评审 R1-GLM-01 的组合：审计列 creator 的属性改名为 auditCreator（四个操作开关关闭），业务列 v_one 的属性改名为 creator，
 * 普通对照 v_dollar 为 normalPrice。
 */
function aliasCase(base: FixtureCase): FixtureCase {
  const columns = base.columns.map((column) =>
    column.columnName === 'creator'
      ? { ...column, javaField: 'auditCreator', createOperation: false, updateOperation: false, listOperation: false, listOperationResult: true }
      : column,
  );
  if (!columns.some((column) => column.columnName === 'creator')) {
    throw new Error('夹具缺少 creator 列');
  }
  return { name: 'alias', table: base.table, columns: [...columns, aliasColumn('creator', 'v_one'), aliasColumn('normalPrice', 'v_dollar')] };
}

interface ExtraCase {
  name: string;
  table: GenTableInput;
  columns: GenColumnInput[];
  subs: GenSubInput[];
}

/** 以第一个夹具（单表，id 101 为主键，id 102 是字符串字段 name）为底，补一个 Long 字段（关联字段、树表父编号）。 */
function longColumn(base: FixtureCase, id: number, columnName: string, javaField: string): GenColumnInput {
  return {
    ...base.columns[1]!,
    id,
    columnName,
    columnComment: '编号字段',
    javaType: 'Long',
    javaField,
    dictType: '',
    htmlType: 'input',
    listOperationCondition: '=',
    nullable: false,
    primaryKey: false,
  };
}

/**
 * 树表（父编号字段叫 parentId 与 pid 各一个）与三种主子表（普通、ERP、内嵌；一对多与一对一的子表各一张，内嵌再换一次顺序）。
 * 子表关联字段是 Long（生成的后端按 Long 关联）。
 */
function extraCases(base: FixtureCase): ExtraCase[] {
  const parentMenuId = base.table.parentMenuId === null ? null : BigInt(base.table.parentMenuId);
  const master = (templateType: number, extra: Partial<GenTableInput>): GenTableInput =>
    ({ ...base.table, parentMenuId, frontType: 20, templateType, ...extra }) as GenTableInput;
  const tree = (javaField: string, columnName: string, id: number): ExtraCase => ({
    name: `tree-${javaField}`,
    table: master(2, { treeParentColumnId: id, treeNameColumnId: 102 }),
    columns: [...base.columns, longColumn(base, id, columnName, javaField)],
    subs: [],
  });
  const sub = (index: number, className: string, many: boolean): GenSubInput => {
    const joinId = 99100 + index;
    return {
      table: {
        ...base.table,
        parentMenuId,
        id: 9100 + index,
        frontType: 20,
        templateType: 15,
        className,
        classComment: `${className}注释`,
        masterTableId: 9000,
        subJoinColumnId: joinId,
        subJoinMany: many,
      } as GenTableInput,
      columns: [...base.columns, longColumn(base, joinId, 'master_id', 'masterId')],
    };
  };
  const masterCase = (name: string, templateType: number, subs: GenSubInput[]): ExtraCase => ({
    name,
    table: master(templateType, {}),
    columns: base.columns,
    subs,
  });
  return [
    tree('parentId', 'parent_id', 99200),
    tree('pid', 'pid', 99201),
    masterCase('master-normal', 10, [sub(0, 'InfraDemoCourse', true), sub(1, 'InfraDemoProfile', false)]),
    masterCase('master-erp', 11, [sub(0, 'InfraDemoCourse', true), sub(1, 'InfraDemoProfile', false)]),
    masterCase('master-inner', 12, [sub(0, 'InfraDemoCourse', true), sub(1, 'InfraDemoProfile', false)]),
    masterCase('master-inner-reversed', 12, [sub(0, 'InfraDemoProfile', false), sub(1, 'InfraDemoCourse', true)]),
  ];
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
    // BETWEEN 的数组字段：pageReqVO.vm 先 @Schema 再 @DateTimeFormat，类型错误文案按这个顺序列注解
    expect(files.get('controller.ts')).toContain(`birth: query.dateRange('birth', SCHEMA_THEN_DATE_TIME_FORMAT),`);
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

  it('固定列按物理列认定：审计列改了属性名、业务列叫 creator 时各写各的列（R1-GLM-01）', () => {
    const base = fixtures()[0]!;
    const table: GenTableInput = { ...base.table, parentMenuId: null };
    const files = new Map(execute('MYSQL', table, aliasCase(base).columns).map((file) => [file.path.split('.').slice(-2).join('.'), file.code]));
    const repository = files.get('repository.ts') ?? '';
    // 业务列 v_one（属性 creator）进模型并读写自己的列；审计列 creator 的固定属性让名为 $creator
    expect(repository).toContain('    creator: toStringOrNull(row.v_one),');
    expect(repository).toContain('    $creator: toStringOrNull(row.creator),');
    expect(repository).toContain("'v_one', 'v_dollar', 'tenant_id', 'creator',");
    expect(repository).toContain("eqIfPresent(query, qualifiedColumn(manager, 't', 'v_one'), req.creator);");
    expect(repository).not.toContain('auditCreator: toStringOrNull');
    const service = files.get('service.ts') ?? '';
    expect(service).toContain("setIfNotNull(values, 'v_one', req.creator);");
    expect(service).not.toContain("setIfNotNull(values, 'creator'");
    const dto = files.get('dto.ts') ?? '';
    // 响应：业务属性 creator 取业务列，审计列按改后的 JSON 键 auditCreator 取固定属性
    expect(dto).toContain('    creator: row.creator,');
    expect(dto).toContain('    auditCreator: row.$creator,');
    expect(dto).not.toContain('  auditCreator!:');
    // 分页条件里的 page 与主键属性同样让名
    const paged = execute('MYSQL', table, [...base.columns, aliasColumn('page', 'v_page')]);
    const pagedRepository = paged.find((file) => file.path.endsWith('.repository.ts'))?.code ?? '';
    expect(pagedRepository).toContain('PageQuery {\n  $page: PageParam;\n');
    expect(pagedRepository).toContain('  page: string | null;\n}');
    expect(pagedRepository).toContain("eqIfPresent(query, qualifiedColumn(manager, 't', 'v_page'), req.page);");
    expect(pagedRepository).toContain('      req.$page,\n');
    expect(paged.find((file) => file.path.endsWith('.controller.ts'))?.code).toContain('      $page: query.page(true),\n');
    const keyed = base.columns.map((column) => (column.primaryKey ? { ...column, javaField: 'uid' } : column));
    const keyedRepository = execute('MYSQL', table, [...keyed, aliasColumn('id', 'v_id')]).find((file) => file.path.endsWith('.repository.ts'))?.code ?? '';
    expect(keyedRepository).toContain('    $id: toBigInt(row.id),');
    expect(keyedRepository).toContain('    id: toStringOrNull(row.v_id),');
  });

  it('重复的属性名同 Java 照常生成，模块说明写明冲突，不略过任何一列', () => {
    const base = fixtures()[0]!;
    const table: GenTableInput = { ...base.table, parentMenuId: null };
    const generate = (...extra: GenColumnInput[]): GenFile[] => execute('MYSQL', table, [...base.columns, ...extra]);
    const files = generate(aliasColumn('sharedPrice', 'v_first'), aliasColumn('sharedPrice', 'v_second'));
    expect(files.length).toBe(10);
    const service = files.find((file) => file.path.endsWith('.service.ts'))?.code ?? '';
    expect(service).toContain("setIfNotNull(values, 'v_first', req.sharedPrice);");
    expect(service).toContain("setIfNotNull(values, 'v_second', req.sharedPrice);");
    expect(files.find((file) => file.path.endsWith('.module.ts'))?.code).toContain(
      '注意：属性名 sharedPrice 重复（字段 v_first、v_second），一个 JSON 键带不了两个值，生成物不能通过编译，请调整字段的 Java 属性名。',
    );
    // 只差大小写是两个属性，没有冲突说明
    const cased = generate(aliasColumn('priceTag', 'v_small'), aliasColumn('PriceTag', 'v_cap'));
    expect(cased.find((file) => file.path.endsWith('.module.ts'))?.code).not.toContain('注意：');
  });

  // 每个夹具生成的代码写到 src 下的临时目录（相对路径引用 framework），经 tsc 与 ESLint 检查，结束后删除
  it('能通过 tsc 与 ESLint', () => {
    const cases = fixtures();
    cases.push(oddCase(cases[0]!), aliasCase(cases[0]!));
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
    // 树表（6 个后端文件）与主子表（6 个加每张子表一个 repository）一并检查
    let extra = 0;
    extraCases(fixtures()[0]!).forEach((c, index) => {
      for (const file of execute('MYSQL', c.table, c.columns, c.subs)) {
        if (!file.path.startsWith('nodejs/src/')) {
          continue;
        }
        const target = join(CHECK_DIR, `x${String(index).padStart(2, '0')}`, file.path.split('/').slice(-2).join('/'));
        mkdirSync(dirname(target), { recursive: true });
        writeFileSync(target, file.code.replaceAll("from '../../framework/", "from '../../../framework/"));
        extra++;
      }
    });
    expect(extra).toBe(2 * 6 + 4 * 8);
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
    // 主机繁忙时 tsc 与 ESLint 合计可到十几分钟
  }, 1_800_000);

  // 加载上一条写出的控制器，生成真实的接口文档。c00 单表；x00 树表；x02～x04 普通、ERP、内嵌主子表
  it.each([
    ['c00', 'page', []],
    ['x00', 'list', []],
    ['x02', 'page', ['list-by-master-id', 'get-by-master-id']],
    ['x03', 'page', ['page', 'create', 'update', 'delete', 'delete-list', 'get']],
    ['x04', 'page', ['list-by-master-id', 'get-by-master-id']],
  ] as const)('接口文档写明参数、请求与响应：%s', async (dir, query, subPaths) => {
    const business = readdirSync(join(CHECK_DIR, dir))[0]!;
    const file = join(CHECK_DIR, dir, business, `${business}.controller.ts`);
    const controller = Object.values((await import(file)) as Record<string, Type>)[0]!;
    const dependencies = Reflect.getMetadata('self:paramtypes', controller) as Array<{ param: Type }>;
    class DocsModule {}
    Module({ controllers: [controller], providers: dependencies.map(({ param }) => ({ provide: param, useValue: {} })) })(DocsModule);
    const server = express();
    const app = await NestFactory.create(DocsModule, new ExpressAdapter(server), { logger: false, abortOnError: false });
    try {
      registerOpenAPI(app, server, false);
      await app.listen(0, '127.0.0.1');
      const doc = (await (await fetch(`${await app.getUrl()}/v3/api-docs`)).json()) as OpenAPIObject;
      const text = JSON.stringify(doc);
      for (const [, name] of text.matchAll(/"#\/components\/schemas\/([^"]+)"/g)) {
        expect(doc.components?.schemas).toHaveProperty(name!);
      }
      const base = Object.keys(doc.paths).find((path) => path.endsWith('/export-excel'))!.replace(/\/export-excel$/, '');
      const data = (operation: OperationObject | undefined): SchemaObject =>
        (operation?.responses['200'] as { content: Record<string, { schema: SchemaObject }> }).content['application/json']!.schema.properties!
          .data as SchemaObject;
      for (const [path, item] of Object.entries(doc.paths)) {
        for (const method of ['get', 'post', 'put', 'delete'] as const) {
          const operation = item[method];
          if (operation === undefined) {
            continue;
          }
          expect(operation.summary, `${method} ${path}`).toMatch(/^(创建|更新|删除|批量删除|获得|导出)/);
          expect(operation.tags).toEqual([expect.stringMatching(/^(管理后台|用户 App) - /)]);
          if (!path.endsWith('/export-excel')) {
            expect(Object.keys(data(operation)).length, `${method} ${path}`).toBeGreaterThan(0);
          }
          if (method === 'post' || method === 'put') {
            expect(operation.requestBody).toMatchObject({ content: { 'application/json': { schema: { $ref: expect.any(String) as string } } } });
          } else {
            expect(operation.parameters?.filter((p) => 'in' in p && p.in === 'query').length, `${method} ${path}`).toBeGreaterThan(0);
          }
        }
      }
      expect(doc.paths[`${base}/export-excel`]!.get!.responses['200']).toMatchObject({
        content: { 'application/vnd.ms-excel': { schema: { type: 'string', format: 'binary' } } },
      });
      const rows = data(doc.paths[`${base}/${query}`]!.get);
      const names = doc.paths[`${base}/${query}`]!.get!.parameters!.map((p) => ('name' in p ? p.name : ''));
      const item = (query === 'page' ? (rows.properties!.list as SchemaObject) : rows).items as SchemaObject;
      expect(item.properties).toHaveProperty('id');
      expect(names.includes('pageNo')).toBe(query === 'page');
      expect(doc.paths[`${base}/delete-list`] === undefined).toBe(query === 'list');
      // 子表接口在 `{base}/{子表}/…` 下
      const subs = Object.keys(doc.paths).filter((path) => path.startsWith(`${base}/`) && path.slice(base.length + 1).includes('/'));
      expect([...new Set(subs.map((path) => path.slice(path.lastIndexOf('/') + 1)))].sort()).toEqual([...subPaths].sort());
      if (dir === 'x02' || dir === 'x04') {
        // 主表保存时带子表：一对多是数组，一对一是对象，都引用子表的请求结构
        const save = Object.entries(doc.components!.schemas!).find(([name]) => name.endsWith('SaveReqVO'))![1] as SchemaObject;
        expect(save.properties!.demoCourses).toMatchObject({ type: 'array', items: { $ref: '#/components/schemas/DemoCourseItem' } });
        expect(save.properties!.demoProfile).toMatchObject({ allOf: [{ $ref: '#/components/schemas/DemoProfileItem' }] });
      }
    } finally {
      await app.close();
    }
  }, 60_000);

  // serviceImpl.vm：updateXxxList 对 null 列表抛空指针、事务回滚，createXxxList 对空列表直接返回
  it('主子表更新时没有带子表列表按系统异常，不删除子表；传空列表才清空', async () => {
    const dir = join(CHECK_DIR, 'x02');
    const business = readdirSync(dir)[0]!;
    interface GeneratedService {
      createDemo01Contact(ts: TenantScope, operator: bigint | null, req: unknown): Promise<bigint>;
      updateDemo01Contact(ts: TenantScope, operator: bigint | null, req: unknown): Promise<void>;
    }
    const { Demo01ContactService: Service } = (await import(join(dir, business, `${business}.service.ts`))) as Record<
      string,
      new (...dependencies: unknown[]) => GeneratedService
    >;
    const removed: bigint[] = [];
    const master = { selectById: async () => ({}), insert: async () => 9n, updateById: async () => undefined };
    const courses = {
      selectListByMasterId: async () => [{ id: 1n }, { id: 2n }],
      deleteByIds: async (_manager: unknown, _ts: unknown, ids: bigint[]) => {
        removed.push(...ids);
      },
    };
    const dataSource = { manager: {}, transaction: (work: (manager: unknown) => unknown) => work({}) };
    const service = new Service!(dataSource, master, courses, {}, { format: () => '2026-01-02 03:04:05.000' });
    // 没有列出的字段都是 null
    const request = (fields: Record<string, unknown>): unknown =>
      new Proxy(fields, { get: (target, name) => target[name as string] ?? null });
    const ts = TenantScope.of(1n);
    await expect(service.updateDemo01Contact(ts, null, request({ id: 5n }))).rejects.toBeInstanceOf(SystemError);
    expect(removed).toEqual([]);
    await service.updateDemo01Contact(ts, null, request({ id: 5n, demoCourses: [] }));
    expect(removed).toEqual([1n, 2n]);
    expect(await service.createDemo01Contact(ts, null, request({}))).toBe(9n);
  }, 60_000);

  // serviceImpl.vm：list.forEach(o -> o.setXxx(...)) 遇到 null 成员抛空指针；CollectionUtils#diffList 每条旧数据只匹配第一个同编号的成员
  it('主子表的子表列表含 null 成员按系统异常，不写子表；编号重复时只更新第一条，第二条按新增，顺序是新增、更新、删除', async () => {
    const dir = join(CHECK_DIR, 'x02');
    const business = readdirSync(dir)[0]!;
    interface GeneratedService {
      createDemo01Contact(ts: TenantScope, operator: bigint | null, req: unknown): Promise<bigint>;
      updateDemo01Contact(ts: TenantScope, operator: bigint | null, req: unknown): Promise<void>;
    }
    const { Demo01ContactService: Service } = (await import(join(dir, business, `${business}.service.ts`))) as Record<
      string,
      new (...dependencies: unknown[]) => GeneratedService
    >;
    const calls: string[] = [];
    const master = {
      selectById: async () => ({}),
      insert: async () => {
        calls.push('主表新增');
        return 9n;
      },
      updateById: async () => {
        calls.push('主表更新');
      },
    };
    const courses = {
      selectListByMasterId: async () => [{ id: 1n }, { id: 2n }],
      insert: async (_manager: unknown, values: Record<string, unknown>) => {
        calls.push(`新增 ${String(values.id)} ${String(values.name)}`);
      },
      updateById: async (_manager: unknown, _ts: unknown, id: bigint, values: Record<string, unknown>) => {
        calls.push(`更新 ${id} ${String(values.name)}`);
      },
      deleteByIds: async (_manager: unknown, _ts: unknown, ids: bigint[]) => {
        calls.push(`删除 ${ids.join()}`);
      },
    };
    const dataSource = {
      manager: {},
      transaction: async (work: (manager: unknown) => Promise<unknown>) => {
        try {
          return await work({});
        } catch (error) {
          calls.push('回滚');
          throw error;
        }
      },
    };
    const service = new Service!(dataSource, master, courses, {}, { format: () => '2026-01-02 03:04:05.000' });
    const request = (fields: Record<string, unknown>): unknown =>
      new Proxy(fields, { get: (target, name) => target[name as string] ?? null });
    const ts = TenantScope.of(1n);
    const row = (id: string, name: string): unknown => ({ id: new JsonNumber(id), name });
    await expect(service.createDemo01Contact(ts, null, request({ demoCourses: [row('1', '甲'), null] }))).rejects.toBeInstanceOf(SystemError);
    expect(calls.splice(0)).toEqual(['主表新增', '回滚']);
    await expect(service.updateDemo01Contact(ts, null, request({ id: 5n, demoCourses: [row('1', '甲'), null] }))).rejects.toBeInstanceOf(SystemError);
    expect(calls.splice(0)).toEqual(['主表更新', '回滚']);
    await service.updateDemo01Contact(ts, null, request({ id: 5n, demoCourses: [row('1', '甲'), row('1', '乙'), row('7', '丙')] }));
    expect(calls).toEqual(['主表更新', '新增 1 乙', '新增 7 丙', '更新 1 甲', '删除 2']);
  }, 60_000);
});
