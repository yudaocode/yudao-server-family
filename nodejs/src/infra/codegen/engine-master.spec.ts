import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { execute, type GenColumnInput, type GenFile, type GenSubInput, type GenTableInput } from './engine/engine.js';

/** fixtures.json 的一个单表用例（与 engine.spec.ts 共用）。 */
interface FixtureCase {
  name: string;
  dbType?: string;
  table: Omit<GenTableInput, 'parentMenuId'> & { parentMenuId: number | null };
  columns: GenColumnInput[];
}

/** master-fixtures.json 的一个主子表用例引用：由 fixtures.json 的单表用例拼出（规则见其 source）。 */
interface MasterRef {
  name: string;
  templateType: number;
  master: string;
  subs: Array<{ case: string; className: string; many: boolean }>;
  blank?: { pick: 'join' | 'other'; flags: Partial<GenColumnInput> };
}

interface GoldenCase {
  case: string;
  error?: boolean;
  files: Array<[string, string]>;
}

interface MasterCase {
  name: string;
  table: GenTableInput;
  columns: GenColumnInput[];
  subTables: GenSubInput[];
}

const readJson = <T>(name: string): T => JSON.parse(readFileSync(new URL(`./testdata/${name}`, import.meta.url), 'utf8')) as T;

/** 与生成 Java 基准时一致的展开：主表编号 9000，子表编号 9100 起，templateType 15，关联字段取第一个非主键、属性名非空的字段。 */
function expand(ref: MasterRef, cases: Map<string, FixtureCase>): MasterCase {
  const tableOf = (c: FixtureCase, templateType: number, className: string, tableId: number): { table: GenTableInput; columns: GenColumnInput[] } => ({
    table: {
      ...c.table,
      id: tableId,
      templateType,
      className,
      frontType: 20,
      parentMenuId: c.table.parentMenuId === null ? null : BigInt(c.table.parentMenuId),
    } as GenTableInput,
    columns: c.columns.map((column) => ({ ...column, tableId })),
  });
  const master = tableOf(cases.get(ref.master)!, ref.templateType, cases.get(ref.master)!.table.className, 9000);
  const subTables = ref.subs.map((sub, i) => {
    const built = tableOf(cases.get(sub.case)!, 15, sub.className, 9100 + i);
    const join = built.columns.find((column) => !column.primaryKey && (column.javaField ?? '') !== '');
    expect(join, ref.name).toBeDefined();
    Object.assign(built.table, { masterTableId: 9000, subJoinColumnId: join!.id, subJoinMany: sub.many, parentMenuId: master.table.parentMenuId });
    return { table: built.table, columns: built.columns };
  });
  const blank = ref.blank;
  if (blank !== undefined) {
    const first = subTables[0]!;
    const joinId = first.table.subJoinColumnId;
    const index = first.columns.findIndex((column) => (blank.pick === 'join' ? column.id === joinId : column.id !== joinId && !column.primaryKey));
    first.columns[index] = { ...first.columns[index]!, javaField: '', ...blank.flags };
  }
  return { name: ref.name, table: master.table, columns: master.columns, subTables };
}

function load(): { cases: MasterCase[]; golden: Map<string, GoldenCase> } {
  const single = new Map(readJson<{ cases: FixtureCase[] }>('fixtures.json').cases.map((c) => [c.name, c]));
  const cases = readJson<{ cases: MasterRef[] }>('master-fixtures.json').cases.map((ref) => expand(ref, single));
  const golden = new Map(readJson<{ cases: GoldenCase[] }>('master-golden.json').cases.map((item) => [item.case, item]));
  return { cases, golden };
}

const { cases, golden } = load();

function run(c: MasterCase): GenFile[] {
  return execute('MYSQL', c.table, c.columns, c.subTables);
}

function filesOf(name: string): Map<string, string> {
  const c = cases.find((item) => item.name === name);
  expect(c, name).toBeDefined();
  return new Map(run(c!).map((file) => [file.path, file.code]));
}

const sha = (text: string): string => createHash('sha256').update(text, 'utf8').digest('hex');

describe('主子表代码生成与 Java 对照', () => {
  it('夹具与基准一一对应', () => {
    expect(cases.length).toBeGreaterThanOrEqual(50);
    expect(golden.size).toBe(cases.length);
    expect([...golden.values()].filter((item) => item.error === true)).toHaveLength(2);
  });

  // sql/sql.sql 与 Vue3 Element Plus 的文件（含 components/ 下子表组件）与 Java 实跑逐字节一致（SHA-256，基准取自 PHP 端对固定 Java
  // 9be291b8 的实跑）；Java 报错的夹具同样报错
  it.each(cases.map((c) => [c.name, c] as const))('%s', (_name, c) => {
    const want = golden.get(c.name);
    expect(want).toBeDefined();
    if (want?.error === true) {
      expect(() => run(c)).toThrow('Java 属性名为空');
      return;
    }
    const got = run(c)
      .filter((file) => file.path === 'sql/sql.sql' || file.path.startsWith('yudao-ui-'))
      .map((file) => [file.path, sha(file.code)]);
    expect(got).toEqual(want?.files);
  });

  it('文件清单与顺序：普通模式只有子表表单，ERP、内嵌模式再加子表列表', () => {
    const vue = 'yudao-ui-admin-vue3/src/views/infra/demo01contact/';
    const api = 'yudao-ui-admin-vue3/src/api/infra/demo01contact/index.ts';
    const vuePaths = (name: string): string[] => [...filesOf(name).keys()].filter((path) => path.startsWith('yudao-ui-'));
    expect(vuePaths('master-normal')).toEqual([
      `${vue}index.vue`,
      `${vue}Demo01ContactForm.vue`,
      `${vue}components/DemoCourseForm.vue`,
      `${vue}components/InfraDemoGradeForm.vue`,
      api,
    ]);
    for (const name of ['master-erp', 'master-inner']) {
      expect(vuePaths(name)).toEqual([
        `${vue}index.vue`,
        `${vue}Demo01ContactForm.vue`,
        `${vue}components/DemoCourseForm.vue`,
        `${vue}components/InfraDemoGradeForm.vue`,
        `${vue}components/DemoCourseList.vue`,
        `${vue}components/InfraDemoGradeList.vue`,
        api,
      ]);
    }
  });

  it('内嵌模式的子表表单与普通模式相同（form_sub_inner 只 #parse form_sub_normal）', () => {
    const normal = filesOf('master-normal');
    const inner = filesOf('master-inner');
    const form = 'yudao-ui-admin-vue3/src/views/infra/demo01contact/components/DemoCourseForm.vue';
    expect(inner.get(form)).toBe(normal.get(form));
  });
});
