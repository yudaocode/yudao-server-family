import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { execute, type GenColumnInput, type GenFile, type GenSubInput, type GenTableInput } from './engine/engine.js';

/**
 * 树表与主子表后端（NestJS）的生成结果。
 *
 * Vue3 与 SQL 的树表、主子表输出按 Java 实跑逐字节对照，见 engine.spec.ts、engine-master.spec.ts。
 * 后端是 NestJS，没有 Java 对应物，断言按 serviceImpl.vm、controller.vm、errorcode.vm 的结构与逻辑。
 */
interface FixtureCase {
  table: Omit<GenTableInput, 'parentMenuId'> & { parentMenuId: number | null };
  columns: GenColumnInput[];
}

const base = (JSON.parse(readFileSync(new URL('./testdata/fixtures.json', import.meta.url), 'utf8')) as { cases: FixtureCase[] }).cases[0]!;
const parentMenuId = base.table.parentMenuId === null ? null : BigInt(base.table.parentMenuId);

const longColumn = (id: number, columnName: string, javaField: string): GenColumnInput => ({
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
});

const tableOf = (extra: Partial<GenTableInput>): GenTableInput => ({ ...base.table, parentMenuId, frontType: 20, ...extra }) as GenTableInput;

function treeFiles(nameColumnId = 102, columns: GenColumnInput[] = [...base.columns, longColumn(99200, 'parent_id', 'parentId')]): Map<string, string> {
  const files = execute('MYSQL', tableOf({ templateType: 2, treeParentColumnId: 99200, treeNameColumnId: nameColumnId }), columns);
  return new Map(files.map((file) => [file.path, file.code]));
}

const sub = (index: number, className: string, many: boolean): GenSubInput => ({
  table: {
    ...base.table,
    parentMenuId,
    id: 9100 + index,
    frontType: 20,
    templateType: 15,
    className,
    classComment: `${className}注释`,
    masterTableId: 9000,
    subJoinColumnId: 99100 + index,
    subJoinMany: many,
  } as GenTableInput,
  columns: [...base.columns, longColumn(99100 + index, 'master_id', 'masterId')],
});

function masterFiles(templateType: number, subs: GenSubInput[]): GenFile[] {
  return execute('MYSQL', tableOf({ templateType }), base.columns, subs);
}

const code = (files: GenFile[] | Map<string, string>, suffix: string): string => {
  const entries = files instanceof Map ? [...files] : files.map((file) => [file.path, file.code] as const);
  const found = entries.find(([path]) => path.endsWith(suffix));
  expect(found, suffix).toBeDefined();
  return found![1];
};

describe('树表代码生成', () => {
  const files = treeFiles();
  const vue = 'yudao-ui-admin-vue3/src/views/infra/demo01contact/';

  it('文件清单：6 个后端文件、sql、index、表单、api', () => {
    expect([...files.keys()]).toEqual([
      'nodejs/src/infra/demo01contact/demo01contact.repository.ts',
      'nodejs/src/infra/demo01contact/demo01contact.service.ts',
      'nodejs/src/infra/demo01contact/demo01contact.dto.ts',
      'nodejs/src/infra/demo01contact/demo01contact.controller.ts',
      'nodejs/src/infra/demo01contact/demo01contact.module.ts',
      'nodejs/src/infra/demo01contact/demo01contact.error-code.ts',
      'sql/sql.sql',
      `${vue}index.vue`,
      `${vue}Demo01ContactForm.vue`,
      'yudao-ui-admin-vue3/src/api/infra/demo01contact/index.ts',
    ]);
  });

  it('列表页：树形表格、展开折叠，查询参数没有分页、没有批量删除', () => {
    const index = files.get(`${vue}index.vue`)!;
    expect(index).toContain("import { handleTree } from '@/utils/tree'");
    expect(index).toContain('toggleExpandAll');
    expect(index).toContain(`handleTree(data, 'id', 'parentId')`);
    expect(index).toContain('Demo01ContactApi.getDemo01ContactList(queryParams)');
    // index.vue.vm 第 244–250 行的分页组件不在 templateType 判断里，树表同样输出（Java 照此生成）；
    // total 与查询参数的 pageNo、pageSize 在第 309、314 行 `templateType != 2` 分支内，树表没有
    expect(index).toContain('<Pagination');
    expect(index).not.toContain('pageNo: 1');
    expect(index).not.toContain('handleDeleteBatch');
  });

  it('表单：父级是下拉树，名字字段为 name 时用默认 defaultProps', () => {
    const form = files.get(`${vue}Demo01ContactForm.vue`)!;
    expect(form).toContain("import { defaultProps, handleTree } from '@/utils/tree'");
    expect(form).toContain('el-tree-select');
    expect(form).toContain('const demo01ContactTree = ref()');
    expect(form).toContain('getDemo01ContactTree');
    expect(form).toContain('<el-tree-select');
    expect(form).toContain(':props="defaultProps"');
    expect(form).toContain(`root.children = handleTree(data, 'id', 'parentId')`);
  });

  it('名字字段不叫 name 时，下拉树的 label 指向名字字段', () => {
    const renamed = base.columns.map((column) => (column.id === 102 ? { ...column, javaField: 'title' } : column));
    const form = treeFiles(102, [...renamed, longColumn(99200, 'parent_id', 'parentId')]).get(`${vue}Demo01ContactForm.vue`)!;
    expect(form).toContain(`:props="{...defaultProps, label: 'title'}"`);
  });

  it('api：树表用列表接口，数据有 children', () => {
    const api = files.get('yudao-ui-admin-vue3/src/api/infra/demo01contact/index.ts')!;
    expect(api).toContain('children?: Demo01Contact[]');
    expect(api).toContain('getDemo01ContactList');
    expect(api).not.toContain('getDemo01ContactPage');
    expect(api).not.toContain('deleteDemo01ContactList');
  });

  it('后端 service：父级校验（根、自己、不存在、环路）、名字唯一、有子级不能删，没有批量删除', () => {
    const service = files.get('nodejs/src/infra/demo01contact/demo01contact.service.ts')!;
    expect(service).toContain('await this.validateParentDemo01Contact(ts, null, req.parentId);');
    expect(service).toContain('await this.validateDemo01ContactNameUnique(ts, id, req.parentId, req.name);');
    expect(service).toContain('if (parentId === null || parentId === 0n) {');
    expect(service).toContain('DEMO01_CONTACT_PARENT_ERROR');
    expect(service).toContain('DEMO01_CONTACT_PARENT_NOT_EXITS');
    expect(service).toContain('DEMO01_CONTACT_PARENT_IS_CHILD');
    expect(service).toContain('i < 32767');
    expect(service).toContain('selectCountByParentId(this.manager, ts, id)');
    expect(service).toContain('DEMO01_CONTACT_EXITS_CHILDREN');
    expect(service).toContain('DEMO01_CONTACT_NAME_DUPLICATE');
    expect(service).toContain('getDemo01ContactList(ts: TenantScope, req: Demo01ContactListQuery)');
    expect(service).not.toContain('deleteDemo01ContactList');
    expect(service).not.toContain('getDemo01ContactPage');
  });

  it('后端 controller：/list 代替 /page，没有 delete-list', () => {
    const controller = files.get('nodejs/src/infra/demo01contact/demo01contact.controller.ts')!;
    expect(controller).toContain("'/infra/demo01-contact/list'");
    expect(controller).not.toContain('/page');
    expect(controller).not.toContain('delete-list');
    expect(controller).toContain('const req: Demo01ContactListQuery = {');
    expect(controller).toContain("'/infra/demo01-contact/export-excel', requirePermission('infra:demo01-contact:export')");
    expect(controller).toContain('const rows = await this.service.getDemo01ContactList(ts, req);');
    expect(controller).toContain("multiDictColumn('标签'");
    expect(controller).toContain('jsonArrayText(row.refIds)');
    expect(controller).not.toContain('PAGE_SIZE_NONE');
  });

  it('后端 repository：列表查询、按父级计数与按父级加名字查询', () => {
    const repository = files.get('nodejs/src/infra/demo01contact/demo01contact.repository.ts')!;
    expect(repository).toContain('export interface Demo01ContactListQuery {');
    expect(repository).not.toContain('PageQuery');
    expect(repository).toContain('selectList(');
    expect(repository).toContain('selectCountByParentId(');
    expect(repository).toContain('selectByParentIdAndName(');
  });

  it('后端错误码：树表的 5 个错误码', () => {
    const errorCode = files.get('nodejs/src/infra/demo01contact/demo01contact.error-code.ts')!;
    for (const name of ['EXITS_CHILDREN', 'PARENT_NOT_EXITS', 'PARENT_ERROR', 'NAME_DUPLICATE', 'PARENT_IS_CHILD']) {
      expect(errorCode).toContain(`DEMO01_CONTACT_${name}:`);
    }
    expect(errorCode).toContain('存在存在子示例联系人，无法删除');
    expect(errorCode).toContain('已经存在该名字的示例联系人');
  });

  it('父编号或名字字段找不到时按系统异常（Java 空指针），不是 501', () => {
    const run = (parent: number | null, name: number | null): GenFile[] =>
      execute('MYSQL', tableOf({ templateType: 2, treeParentColumnId: parent, treeNameColumnId: name }), [...base.columns, longColumn(99200, 'parent_id', 'parentId')]);
    expect(() => run(99999, 102)).toThrow('父编号字段不存在');
    expect(() => run(99200, null)).toThrow('名字字段不存在');
  });
});

describe('主子表后端（NestJS）', () => {
  const normal = masterFiles(10, [sub(0, 'InfraDemoCourse', true), sub(1, 'InfraDemoProfile', false)]);
  const erp = masterFiles(11, [sub(0, 'InfraDemoCourse', true), sub(1, 'InfraDemoProfile', false)]);
  const backend = (files: GenFile[]): string[] => files.filter((file) => file.path.startsWith('nodejs/')).map((file) => file.path);

  it('文件清单：主表 6 个文件，每张子表一个 repository（排在主表 repository 之后）', () => {
    const dir = 'nodejs/src/infra/demo01contact/';
    expect(backend(normal)).toEqual([
      `${dir}demo01contact.repository.ts`,
      `${dir}demo01contact.demo-course.repository.ts`,
      `${dir}demo01contact.demo-profile.repository.ts`,
      `${dir}demo01contact.service.ts`,
      `${dir}demo01contact.dto.ts`,
      `${dir}demo01contact.controller.ts`,
      `${dir}demo01contact.module.ts`,
      `${dir}demo01contact.error-code.ts`,
    ]);
    expect(code(normal, 'demo01contact.module.ts')).toContain('providers: [Demo01ContactRepository, DemoCourseRepository, DemoProfileRepository, Demo01ContactService]');
  });

  it('普通、内嵌模式：创建、更新在事务里带着子表，删除级联子表', () => {
    const service = code(normal, 'demo01contact.service.ts');
    expect(service).toContain('return transaction(this.dataSource, async (manager) => {');
    // 一对多：列表；一对一：单个对象
    expect(service).toContain("parseDemoCourseItems(req.demoCourses, 'demoCourses')");
    expect(service).toContain("parseDemoProfileItem(req.demoProfile, 'demoProfile')");
    expect(service).toContain('await this.createDemoCourseList(manager, ts, operator, id, items0);');
    expect(service).toContain('await this.updateDemoProfile(manager, ts, operator, id, items1);');
    expect(service).toContain('await this.demoCourseRepository.deleteByMasterId(manager, ts, id);');
    expect(service).toContain('await this.demoCourseRepository.deleteByMasterIds(manager, ts, ids);');
    // 一对多更新：按编号比较，新增、修改、删除
    expect(service).toContain('private async updateDemoCourseList(');
    expect(service).toContain('selectListByMasterId(manager, this.clock, ts, joinId)');
    // 一对一更新：insertOrUpdate（编号存在则更新，否则新增）
    expect(service).toContain('private async updateDemoProfile(');
    expect(service).toContain('await this.demoProfileRepository.selectById(manager, this.clock, ts, id)');
    // 子表读取
    expect(service).toContain('getDemoCourseListByMasterId(ts: TenantScope, joinId: bigint)');
    expect(service).toContain('getDemoProfileByMasterId(ts: TenantScope, joinId: bigint)');
    const dto = code(normal, 'demo01contact.dto.ts');
    expect(dto).toContain("@Field('any')\n  demoCourses!: unknown;");
    expect(dto).toContain("@Field('any')\n  demoProfile!: unknown;");
    const controller = code(normal, 'demo01contact.controller.ts');
    expect(controller).toContain("'/infra/demo01-contact/demo-course/list-by-master-id'");
    expect(controller).toContain("'/infra/demo01-contact/demo-profile/get-by-master-id'");
    // 子表接口沿用主表的权限前缀
    expect(controller).toContain("requirePermission('infra:demo01-contact:query')");
    expect(controller).not.toContain('demo-course/page');
  });

  it('ERP 模式：主表 SaveReqVO 没有子表字段，子表单独分页与增删改查，一对一创建时校验已存在', () => {
    expect(code(erp, 'demo01contact.dto.ts')).not.toContain("@Field('any')");
    const service = code(erp, 'demo01contact.service.ts');
    expect(service).toContain('getDemoCoursePage(ts: TenantScope, page: PageParam, joinId: bigint)');
    expect(service).toContain('createDemoProfile(ts: TenantScope, operator: bigint | null, req: DemoProfileItem)');
    expect(service).toContain('DEMO_PROFILE_EXISTS');
    expect(service).toContain('DEMO_COURSE_NOT_EXISTS');
    expect(service).not.toContain('DEMO_COURSE_EXISTS');
    // 主表创建不带事务，删除仍级联子表
    expect(service).toContain('async createDemo01Contact(');
    expect(service).toContain('await this.demoCourseRepository.deleteByMasterId(manager, ts, id);');
    const controller = code(erp, 'demo01contact.controller.ts');
    for (const path of ['page', 'create', 'update', 'delete', 'delete-list', 'get']) {
      expect(controller).toContain(`'/infra/demo01-contact/demo-course/${path}'`);
    }
    const errorCode = code(erp, 'demo01contact.error-code.ts');
    expect(errorCode).toContain('DEMO_COURSE_NOT_EXISTS:');
    expect(errorCode).toContain('DEMO_PROFILE_NOT_EXISTS:');
    expect(errorCode).toContain('DEMO_PROFILE_EXISTS:');
  });

  it('子表 repository：按关联字段查询与删除，ERP 再加分页', () => {
    const repository = code(normal, 'demo01contact.demo-course.repository.ts');
    expect(repository).toContain('selectListByMasterId(');
    expect(repository).toContain('deleteByMasterIds(');
    expect(repository).not.toContain('selectPageByMasterId');
    expect(repository).not.toContain('PageQuery');
    expect(code(erp, 'demo01contact.demo-course.repository.ts')).toContain('selectPageByMasterId(');
  });

  it('模板类型 15（子表单独生成）按单表生成', () => {
    const single = execute('MYSQL', tableOf({ templateType: 15 }), base.columns);
    expect(single.some((file) => file.path.endsWith('.service.ts'))).toBe(true);
  });
});
