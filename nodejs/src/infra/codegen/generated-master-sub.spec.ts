// 生成的主子表保存中途失败时整体回滚，对照 serviceImpl.vm 的 createXxxList、updateXxxList（9be291b8）：列表含 null 成员时，
// list.forEach(o -> o.setXxx(...)) 抛空指针，之前写入的主表与其它子表随事务回滚。
// 运行真实的生成代码与请求体绑定；数据表是内存替身，事务写在副本上、成功才生效，绕开事务的写入会留在表里。
import { randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { afterAll, describe, expect, it } from 'vitest';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { bindNestedObject } from '../../framework/web/binding/request-body.js';
import { decodeJsonBytes } from '../../framework/web/json/json-decode.js';
import { execute, type GenColumnInput, type GenSubInput, type GenTableInput } from './engine/engine.js';

const CHECK_DIR = fileURLToPath(new URL(`../../zz-codegen-check-${randomBytes(4).toString('hex')}/`, import.meta.url));
afterAll(() => {
  rmSync(CHECK_DIR, { recursive: true, force: true });
});

type TableName = 'master' | 'profile' | 'course';
type Tables = Record<TableName, Map<bigint, Record<string, unknown>>>;
interface Manager {
  tables: Tables;
}
interface GeneratedService {
  createDemo01Contact(ts: TenantScope, operator: bigint | null, req: unknown): Promise<bigint>;
  updateDemo01Contact(ts: TenantScope, operator: bigint | null, req: unknown): Promise<void>;
}

/** 以第一个夹具为主表，档案（一对一）排在课程（一对多）前面：课程列表出错时，主表与档案都已写入。 */
async function generate(templateType: number) {
  const fixtures = JSON.parse(readFileSync(new URL('./testdata/fixtures.json', import.meta.url), 'utf8')) as {
    cases: Array<{ table: Omit<GenTableInput, 'parentMenuId'>; columns: GenColumnInput[] }>;
  };
  const { table, columns } = fixtures.cases[0]!;
  const sub = (id: number, className: string, many: boolean): GenSubInput => ({
    table: {
      ...table,
      parentMenuId: null,
      id,
      frontType: 20,
      templateType: 15,
      className,
      classComment: className,
      masterTableId: 9000,
      subJoinColumnId: id + 1,
      subJoinMany: many,
    } as GenTableInput,
    columns: [...columns, { ...columns[1]!, id: id + 1, columnName: 'master_id', javaField: 'masterId', javaType: 'Long' }],
  });
  const files = execute('MYSQL', { ...table, parentMenuId: null, frontType: 20, templateType } as GenTableInput, columns, [
    sub(9100, 'InfraDemoProfile', false),
    sub(9200, 'InfraDemoCourse', true),
  ]);
  const modules = new Map<string, string>();
  for (const file of files.filter(({ path }) => path.startsWith('nodejs/src/'))) {
    const target = join(CHECK_DIR, `t${templateType}`, basename(dirname(file.path)), basename(file.path));
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, file.code.replaceAll("from '../../framework/", "from '../../../framework/"));
    modules.set(target.split('.').slice(-2, -1)[0]!, target);
  }
  const { Demo01ContactService: Service } = (await import(modules.get('service')!)) as Record<string, new (...dependencies: unknown[]) => GeneratedService>;
  const { Demo01ContactSaveReqVO: SaveReqVO } = (await import(modules.get('dto')!)) as Record<string, new () => object>;
  return { Service: Service!, SaveReqVO: SaveReqVO! };
}

function setup(Service: new (...dependencies: unknown[]) => GeneratedService) {
  const writes: string[] = [];
  const dataSource = {
    tables: {
      master: new Map([[5n, { name: '主表' }]]),
      profile: new Map([[50n, { master_id: 5n, name: '档案' }]]),
      course: new Map([
        [1n, { master_id: 5n, name: '甲' }],
        [2n, { master_id: 5n, name: '乙' }],
      ]),
    } as Tables,
    get manager(): Manager {
      return { tables: this.tables };
    },
    async transaction<T>(work: (manager: Manager) => Promise<T>): Promise<T> {
      const tables = structuredClone(this.tables);
      const result = await work({ tables });
      this.tables = tables;
      return result;
    },
  };
  const repositoryOf = (name: TableName) => ({
    selectById: async ({ tables }: Manager, _clock: unknown, _ts: unknown, id: bigint) => (tables[name].has(id) ? { id } : null),
    selectListByMasterId: async ({ tables }: Manager, _clock: unknown, _ts: unknown, masterId: bigint) =>
      [...tables[name]].filter(([, row]) => row.master_id === masterId).map(([id]) => ({ id })),
    insert: async ({ tables }: Manager, values: Record<string, unknown>) => {
      writes.push(`${name} 新增`);
      const id = 100n + BigInt(tables[name].size);
      tables[name].set(id, values);
      return id;
    },
    updateById: async ({ tables }: Manager, _ts: unknown, id: bigint, values: Record<string, unknown>) => {
      writes.push(`${name} 更新`);
      tables[name].set(id, { ...tables[name].get(id), ...values });
      return 1;
    },
    deleteByIds: async ({ tables }: Manager, _ts: unknown, ids: readonly bigint[]) => {
      ids.forEach((id) => tables[name].delete(id));
      return ids.length;
    },
  });
  const service = new Service(dataSource, repositoryOf('master'), repositoryOf('profile'), repositoryOf('course'), {
    format: () => '2026-01-02 03:04:05.000',
  });
  /** 各表已提交的行：编号与名字，按编号排序。 */
  const rows = () =>
    Object.fromEntries(Object.entries(dataSource.tables).map(([name, table]) => [name, [...table].map(([id, row]) => `${id} ${String(row.name)}`).sort()]));
  return { service, writes, rows };
}

const INITIAL = { master: ['5 主表'], profile: ['50 档案'], course: ['1 甲', '2 乙'] };
const ts = TenantScope.of(1n);

describe('生成的主子表保存中途失败', () => {
  it.each([
    ['普通', 10],
    ['内嵌', 12],
  ])('%s：子表列表是有效行加 null 时按系统异常，已写的主表与档案整体回滚；去掉 null 后全部写入', async (_name, templateType) => {
    const { Service, SaveReqVO } = await generate(templateType);
    const request = (body: object): object => bindNestedObject(decodeJsonBytes(Buffer.from(JSON.stringify(body))), SaveReqVO, 'body')!;
    const created = { name: '新主表', demoProfile: { name: '新档案' } };
    const updated = { id: 5, name: '主表改', demoProfile: { id: 50, name: '档案改' } };
    const changed = [{ id: 1, name: '甲改' }, { name: '丙' }];

    const failed = setup(Service);
    await expect(failed.service.createDemo01Contact(ts, 9n, request({ ...created, demoCourses: [{ name: '丙' }, null] }))).rejects.toBeInstanceOf(SystemError);
    expect(failed.writes.splice(0)).toEqual(['master 新增', 'profile 新增']);
    expect(failed.rows()).toEqual(INITIAL);
    await expect(failed.service.updateDemo01Contact(ts, 9n, request({ ...updated, demoCourses: [...changed, null] }))).rejects.toBeInstanceOf(SystemError);
    expect(failed.writes).toEqual(['master 更新', 'profile 更新']);
    expect(failed.rows()).toEqual(INITIAL);

    const saved = setup(Service);
    await saved.service.updateDemo01Contact(ts, 9n, request({ ...updated, demoCourses: changed }));
    expect(saved.rows()).toEqual({ master: ['5 主表改'], profile: ['50 档案改'], course: ['1 甲改', '102 丙'] });
    expect(await saved.service.createDemo01Contact(ts, 9n, request({ ...created, demoCourses: [{ name: '丁' }] }))).toBe(101n);
    expect(saved.rows()).toMatchObject({ master: ['101 新主表', '5 主表改'], profile: ['101 新档案', '50 档案改'] });
  }, 120_000);
});
