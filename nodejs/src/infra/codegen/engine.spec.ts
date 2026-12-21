import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { execute, type GenColumnInput, type GenTableInput, prettyCode, UnsupportedTemplateError } from './engine/engine.js';

interface FixtureCase {
  name: string;
  dbType?: string;
  table: Omit<GenTableInput, 'parentMenuId'> & { parentMenuId: number | null };
  columns: GenColumnInput[];
}

interface GoldenCase {
  case: string;
  error?: boolean;
  files: Array<[string, string]>;
}

function load(): { fixtures: FixtureCase[]; golden: Map<string, GoldenCase> } {
  const read = (name: string): { cases: unknown[] } =>
    JSON.parse(readFileSync(new URL(`./testdata/${name}`, import.meta.url), 'utf8')) as { cases: unknown[] };
  const fixtures = read('fixtures.json').cases as FixtureCase[];
  const golden = new Map((read('golden.json').cases as GoldenCase[]).map((item) => [item.case, item]));
  return { fixtures, golden };
}

function tableOf(c: FixtureCase): GenTableInput {
  return { ...c.table, parentMenuId: c.table.parentMenuId === null ? null : BigInt(c.table.parentMenuId) };
}

const { fixtures, golden } = load();

describe('代码生成与 Java 对照', () => {
  it('夹具与基准一一对应', () => {
    expect(fixtures.length).toBeGreaterThanOrEqual(50);
    expect(golden.size).toBe(fixtures.length);
    const compared = [...golden.values()].filter((item) => item.error !== true);
    expect(compared.every((item) => item.files.length === 4)).toBe(true);
    expect(compared.length * 4).toBeGreaterThanOrEqual(200);
    expect([...golden.values()].some((item) => item.error === true)).toBe(true);
  });

  const extra = JSON.parse(readFileSync(new URL('./testdata/vben2-golden.json', import.meta.url), 'utf8')) as { cases: GoldenCase[] };
  const fixturesByName = new Map(fixtures.map((c) => [c.name, c]));
  it.each(extra.cases)('Vben2 与 Element Plus 树表：$case', (want) => {
    const tree = want.case === 'tree';
    const c = fixturesByName.get(tree ? 'one' : want.case)!;
    const table = tree
      ? { ...tableOf(c), templateType: 2, treeParentColumnId: 999, treeNameColumnId: 102 }
      : { ...tableOf(c), frontType: 30 };
    const columns = [...c.columns];
    if (tree) {
      columns.splice(2, 0, {
        ...c.columns[1]!, id: 999, columnName: 'parent_id', columnComment: '父编号',
        javaType: 'Long', javaField: 'parentId', listOperationCondition: '=',
      });
    }
    const generate = (): string[][] => execute(c.dbType ?? 'MYSQL', table, columns)
      .filter((file) => file.path === 'sql/sql.sql' || file.path.startsWith('yudao-ui-'))
      .map((file) => [file.path, createHash('sha256').update(file.code, 'utf8').digest('hex')]);
    if (want.error) {
      expect(generate).toThrow();
    } else {
      expect(generate()).toEqual(want.files);
    }
  });

  // sql/sql.sql 与 Vue3 Element Plus 的三个文件与 Java 实跑逐字节一致（SHA-256）；Java 报错的夹具同样报错
  it.each(fixtures.map((c) => [c.name, c] as const))('%s', (_name, c) => {
    const want = golden.get(c.name);
    expect(want).toBeDefined();
    if (want?.error === true) {
      expect(() => execute(c.dbType ?? 'MYSQL', tableOf(c), c.columns)).toThrow();
      return;
    }
    const files = execute(c.dbType ?? 'MYSQL', tableOf(c), c.columns);
    const got = files
      .filter((file) => file.path === 'sql/sql.sql' || file.path.startsWith('yudao-ui-'))
      .map((file) => [file.path, createHash('sha256').update(file.code, 'utf8').digest('hex')]);
    expect(got).toEqual(want?.files);
  });

  it('不支持的前端类型与模板类型', () => {
    const base = fixtures[0]!;
    for (const [frontType, templateType] of [
      [10, 1],
      [40, 1],
      [10, 2],
      [30, 99],
      [40, 11],
      [50, 12],
      [20, 99],
    ] as const) {
      expect(() => execute('MYSQL', { ...tableOf(base), frontType, templateType }, base.columns)).toThrow(UnsupportedTemplateError);
    }
  });

  it('文件顺序：后端、菜单 SQL、Vue', () => {
    const files = execute('MYSQL', tableOf(fixtures[0]!), fixtures[0]!.columns);
    expect(files.map((file) => file.path)).toEqual([
      'nodejs/src/infra/demo01contact/demo01contact.repository.ts',
      'nodejs/src/infra/demo01contact/demo01contact.service.ts',
      'nodejs/src/infra/demo01contact/demo01contact.dto.ts',
      'nodejs/src/infra/demo01contact/demo01contact.controller.ts',
      'nodejs/src/infra/demo01contact/demo01contact.module.ts',
      'nodejs/src/infra/demo01contact/demo01contact.error-code.ts',
      'sql/sql.sql',
      'yudao-ui-admin-vue3/src/views/infra/demo01contact/index.vue',
      'yudao-ui-admin-vue3/src/views/infra/demo01contact/Demo01ContactForm.vue',
      'yudao-ui-admin-vue3/src/api/infra/demo01contact/index.ts',
    ]);
  });

  it('prettyCode：多余逗号、只出现一次的导入与 DICT_TYPE 行', () => {
    expect(prettyCode('a,\n}\nb,\r\n  }\n', 'codegen/vue3/x.vm')).toBe('a\n}\nb\n  }');
    expect(prettyCode('import { getIntDictOptions, DICT_TYPE } from x\n', 'v')).toBe('');
    expect(prettyCode('x getIntDictOptions, DICT_TYPE.A\n', 'v')).toBe('x DICT_TYPE.A\n');
    expect(prettyCode('a\nimport { dateFormatter }\nb\n', 'v')).toBe('a\nb');
  });
});
