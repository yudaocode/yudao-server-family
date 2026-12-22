/**
 * 部门、岗位、字典与参数配置的真库集成：两租户隔离、部门数据权限（含 getDeptDataPermission 的五种范围）、
 * 写入的列与默认值、分页的 MyBatis-Plus 语义。数据现场写入，名称带随机后缀。
 */
import type { DataSource } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { DataPermissionScope } from '../../src/framework/datapermission/data-permission.js';
import { selectPage } from '../../src/framework/db/where.js';
import { ServiceException, SystemError } from '../../src/framework/common/exception/service-exception.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { LongList } from '../../src/framework/web/binding/request-params.js';
import { ConfigRepository } from '../../src/infra/config/config.repository.js';
import { ConfigService } from '../../src/infra/config/config.service.js';
import type { ConfigSaveReqVO } from '../../src/infra/config/config.dto.js';
import type { DeptSaveReqVO } from '../../src/system/dept/dept.dto.js';
import { DeptRepository } from '../../src/system/dept/dept.repository.js';
import { DeptService } from '../../src/system/dept/dept.service.js';
import type { DictDataSaveReqVO, DictTypeSaveReqVO } from '../../src/system/dict/dict.dto.js';
import { DictRepository } from '../../src/system/dict/dict.repository.js';
import { DictService } from '../../src/system/dict/dict.service.js';
import { PermissionRepository } from '../../src/system/grant/permission.repository.js';
import { PermissionService } from '../../src/system/grant/permission.service.js';
import type { PostSaveReqVO } from '../../src/system/post/post.dto.js';
import { PostRepository } from '../../src/system/post/post.repository.js';
import { PostService } from '../../src/system/post/post.service.js';
import { UserRepository } from '../../src/system/user/user.repository.js';
import { bitSql, clock, connect, createTenant, createUser, disconnect, exec, insertId, isPostgres, isSqlServer, suffix } from './support.js';

type Resources = Awaited<ReturnType<typeof connect>>;

let resources: Resources;
let db: DataSource;
let depts: DeptService;
let posts: PostService;
let dicts: DictService;
let configs: ConfigService;
let permissions: PermissionService;
let tenantA: TenantScope;
let tenantB: TenantScope;
const ALL = DataPermissionScope.ignore('集成测试：管理员全部数据');

async function codeOf(action: Promise<unknown>): Promise<number | 'system' | 'ok'> {
  try {
    await action;
    return 'ok';
  } catch (error) {
    if (error instanceof ServiceException) {
      return error.code;
    }
    if (error instanceof SystemError) {
      return 'system';
    }
    throw error;
  }
}

function deptReq(name: string, parentId: bigint | null, extra: Partial<DeptSaveReqVO> = {}): DeptSaveReqVO {
  return { id: null, name, parentId, sort: 1, leaderUserId: null, phone: null, email: null, status: 0, ...extra };
}

async function row(sql: string, parameters: unknown[]): Promise<Record<string, unknown>> {
  const rows = await exec<Array<Record<string, unknown>>>(db, sql, parameters);
  return rows[0] ?? {};
}

async function createRole(tenant: TenantScope, dataScope: number, deptIds: string | null): Promise<bigint> {
  return insertId(
    db,
    'INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) VALUES (?, ?, 1, ?, ?, 0, 2, ?)',
    [`it-${suffix()}`, `it_${suffix()}`, dataScope, deptIds ?? '', String(tenant.id)],
  );
}

async function grant(tenant: TenantScope, userId: bigint, roleId: bigint): Promise<void> {
  await insertId(db, 'INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES (?, ?, ?)', [
    String(userId),
    String(roleId),
    String(tenant.id),
  ]);
}

beforeAll(async () => {
  resources = await connect();
  db = resources.dataSource;
  depts = new DeptService(db, new DeptRepository(), clock);
  posts = new PostService(db, new PostRepository(), clock);
  dicts = new DictService(db, new DictRepository(), clock);
  configs = new ConfigService(db, new ConfigRepository(), clock);
  permissions = new PermissionService(db, new PermissionRepository(), depts, new UserRepository(), clock);
  tenantA = TenantScope.of(await createTenant(db, `it-a-${suffix()}`));
  tenantB = TenantScope.of(await createTenant(db, `it-b-${suffix()}`));
});

afterAll(async () => {
  await disconnect(resources);
});

describe('部门', () => {
  it('两租户隔离：另一个租户看不到、改不到、删不到', async () => {
    const id = await depts.createDept(tenantA, ALL, 1n, deptReq(`研发-${suffix()}`, null, { email: 'a@b.c' }));
    const created = await row('SELECT tenant_id, parent_id, creator, updater, phone, email FROM system_dept WHERE id = ?', [String(id)]);
    expect(created).toMatchObject({ tenant_id: String(tenantA.id), parent_id: '0', creator: '1', updater: '1', phone: null, email: 'a@b.c' });

    expect(await depts.getDept(tenantB, ALL, id)).toBeNull();
    expect((await depts.getDeptList(tenantB, ALL, null, null)).map((d) => d.id)).not.toContain(id);
    expect(await codeOf(depts.updateDept(tenantB, ALL, 2n, deptReq('x', null, { id })))).toBe(1_002_004_002);
    expect(await codeOf(depts.deleteDept(tenantB, ALL, null, id))).toBe(1_002_004_002);
    // 批量删除不校验存在：另一租户的条件匹配不到行
    await depts.deleteDeptList(tenantB, ALL, null, new LongList([id], -1));
    expect(await depts.getDept(tenantA, ALL, id)).not.toBeNull();
  });

  it('父部门校验、同级重名、子部门阻止删除、更新跳过 null 字段', async () => {
    const root = await depts.createDept(tenantA, ALL, 1n, deptReq(`根-${suffix()}`, 0n, { phone: '123' }));
    const child = await depts.createDept(tenantA, ALL, 1n, deptReq(`子-${suffix()}`, root));
    const grandchild = await depts.createDept(tenantA, ALL, 1n, deptReq(`孙-${suffix()}`, child));
    const rootRow = await depts.getDept(tenantA, ALL, root);

    expect(await codeOf(depts.createDept(tenantA, ALL, 1n, deptReq(rootRow?.name ?? '', 0n)))).toBe(1_002_004_000);
    expect(await codeOf(depts.createDept(tenantA, ALL, 1n, deptReq('x', 999_999_999n)))).toBe(1_002_004_001);
    expect(await codeOf(depts.updateDept(tenantA, ALL, 1n, deptReq('x', root, { id: root })))).toBe(1_002_004_004);
    expect(await codeOf(depts.updateDept(tenantA, ALL, 1n, deptReq('x', grandchild, { id: root })))).toBe(1_002_004_007);
    expect(await codeOf(depts.deleteDept(tenantA, ALL, null, root))).toBe(1_002_004_003);
    expect(await codeOf(depts.deleteDeptList(tenantA, ALL, null, new LongList([grandchild, child], -1)))).toBe(1_002_004_003);

    await depts.updateDept(tenantA, ALL, 9n, deptReq(rootRow?.name ?? '', null, { id: root, sort: 5 }));
    const updated = await row('SELECT phone, sort, updater FROM system_dept WHERE id = ?', [String(root)]);
    expect(updated).toMatchObject({ phone: '123', sort: 5, updater: '9' });

    await depts.deleteDeptList(tenantA, ALL, null, new LongList([grandchild], -1));
    expect(await depts.getDept(tenantA, ALL, grandchild)).toBeNull();
    expect(String((await row(`SELECT ${bitSql('deleted')} AS deleted FROM system_dept WHERE id = ?`, [String(grandchild)])).deleted)).toBe('1');
  });

  it('getDeptDataPermission 与数据范围过滤', async () => {
    const root = await depts.createDept(tenantA, ALL, null, deptReq(`范围根-${suffix()}`, 0n));
    const child = await depts.createDept(tenantA, ALL, null, deptReq(`范围子-${suffix()}`, root));
    const grandchild = await depts.createDept(tenantA, ALL, null, deptReq(`范围孙-${suffix()}`, child));
    const other = await depts.createDept(tenantA, ALL, null, deptReq(`范围外-${suffix()}`, 0n));
    const userId = await createUser(db, tenantA.id ?? 0n, `it${suffix()}`, 'pass123');
    await exec(db, 'UPDATE system_users SET dept_id = ? WHERE id = ?', [String(child), String(userId)]);

    // 没有角色：只看本人
    expect(await permissions.getDeptDataPermission(tenantA, userId)).toEqual({ all: false, self: true, deptIds: [] });

    // 本部门及以下（4）
    await grant(tenantA, userId, await createRole(tenantA, 4, null));
    const permission = await permissions.getDeptDataPermission(tenantA, userId);
    expect(permission.all).toBe(false);
    expect(new Set(permission.deptIds)).toEqual(new Set([child, grandchild]));

    const scope = DataPermissionScope.of(userId, permission);
    const visible = (await depts.getDeptList(tenantA, scope, null, null)).map((d) => d.id);
    expect(visible).toEqual(expect.arrayContaining([child, grandchild]));
    expect(visible).not.toContain(root);
    expect(visible).not.toContain(other);
    expect(await depts.getDept(tenantA, scope, root)).toBeNull();
    expect(await codeOf(depts.deleteDeptList(tenantA, scope, null, new LongList([other], -1)))).toBe(1_002_004_008);
    expect(await codeOf(depts.deleteDeptList(tenantA, scope, null, new LongList([grandchild], 1)))).toBe(1_002_004_008);
    // 更新范围外的部门：校验时就看不到
    expect(await codeOf(depts.updateDept(tenantA, scope, userId, deptReq('x', 0n, { id: other })))).toBe(1_002_004_002);

    // 自定义（2）合并本人部门；仅本人（5）；全部（1）
    await grant(tenantA, userId, await createRole(tenantA, 2, `[${other}, ${other}]`));
    await grant(tenantA, userId, await createRole(tenantA, 5, ''));
    const merged = await permissions.getDeptDataPermission(tenantA, userId);
    expect(new Set(merged.deptIds)).toEqual(new Set([child, grandchild, other]));
    expect(merged.self).toBe(true);
    await grant(tenantA, userId, await createRole(tenantA, 1, null));
    expect((await permissions.getDeptDataPermission(tenantA, userId)).all).toBe(true);

    // 另一租户里同一用户编号没有角色
    expect(await permissions.getDeptDataPermission(tenantB, userId)).toEqual({ all: false, self: true, deptIds: [] });
  });
});

describe('岗位', () => {
  const postReq = (name: string, code: string, extra: Partial<PostSaveReqVO> = {}): PostSaveReqVO => ({
    id: null,
    name,
    code,
    sort: 1,
    status: 0,
    remark: null,
    ...extra,
  });

  it('两租户可以同名同编码，查重只在本租户', async () => {
    const name = `岗位-${suffix()}`;
    const code = `code-${suffix()}`;
    const a = await posts.createPost(tenantA, 1n, postReq(name, code));
    const b = await posts.createPost(tenantB, 1n, postReq(name, code));
    expect(a).not.toBe(b);
    expect(await codeOf(posts.createPost(tenantA, 1n, postReq(name, `x-${suffix()}`)))).toBe(1_002_005_002);
    expect(await codeOf(posts.createPost(tenantA, 1n, postReq(`x-${suffix()}`, code)))).toBe(1_002_005_003);
    expect(await posts.getPost(tenantB, a)).toBeNull();
    expect(await codeOf(posts.createPost(tenantA, 1n, postReq(`x-${suffix()}`, `y-${suffix()}`, { status: null })))).toBe('system');

    const page = await posts.getPostPage(tenantA, { page: { pageNo: 1, pageSize: 10 }, code, name: null, status: null });
    expect(page.total).toBe(1n);
    expect(page.list[0]?.id).toBe(a);

    await posts.deletePostList(tenantB, null, [a]);
    expect(await posts.getPost(tenantA, a)).not.toBeNull();
    await posts.deletePost(tenantA, null, a);
    expect(await posts.getPost(tenantA, a)).toBeNull();
  });

  it('分页：-1 查全部、其它负数总数为 0、null 为系统异常、页码越界为空', async () => {
    const code = `pg-${suffix()}`;
    for (let i = 0; i < 3; i++) {
      await posts.createPost(tenantA, 1n, postReq(`分页-${suffix()}`, `${code}-${i}`));
    }
    const query = (pageNo: number | null, pageSize: number | null) =>
      posts.getPostPage(tenantA, { page: { pageNo, pageSize }, code, name: null, status: null });
    const all = await query(1, -1);
    expect([all.list.length, all.total]).toEqual([3, 3n]);
    const negative = await query(1, -5);
    expect([negative.list.length, negative.total]).toEqual([3, 0n]);
    const second = await query(2, 2);
    expect([second.list.length, second.total]).toEqual([1, 3n]);
    expect((await query(1, 2)).list.map((p) => p.code)).toEqual([`${code}-2`, `${code}-1`]);
    expect((await query(9, 2)).list).toEqual([]);
    expect(await codeOf(query(null, 10))).toBe('system');
    expect(await codeOf(query(1, null))).toBe('system');
    expect(await codeOf(selectPage(() => db.createQueryBuilder().from('system_post', 'p'), ['p.id AS id'], [], { pageNo: 1, pageSize: 0 }, (r) => r))).toBe('ok');
  });
});

describe('字典', () => {
  const typeReq = (name: string, type: string, extra: Partial<DictTypeSaveReqVO> = {}): DictTypeSaveReqVO => ({
    id: null,
    name,
    type,
    status: 0,
    remark: null,
    ...extra,
  });
  const dataReq = (dictType: string, value: string, extra: Partial<DictDataSaveReqVO> = {}): DictDataSaveReqVO => ({
    id: null,
    sort: 1,
    label: `标签${value}`,
    value,
    dictType,
    status: 0,
    colorType: null,
    cssClass: null,
    remark: null,
    ...extra,
  });

  it('字典类型与数据：默认值、ALWAYS 字段、删除', async () => {
    const type = `it_${suffix()}`;
    const typeId = await dicts.createDictType(1n, typeReq(`字典-${suffix()}`, type));
    expect(await row('SELECT deleted_time FROM system_dict_type WHERE id = ?', [String(typeId)])).toMatchObject({
      deleted_time: '1970-01-01 00:00:00',
    });
    expect(await codeOf(dicts.createDictType(1n, typeReq(`x-${suffix()}`, type)))).toBe(1_002_006_004);

    const dataId = await dicts.createDictData(1n, dataReq(type, '1', { cssClass: 'c' }));
    expect(await row('SELECT color_type, css_class FROM system_dict_data WHERE id = ?', [String(dataId)])).toMatchObject({
      color_type: '',
      css_class: 'c',
    });
    expect(await codeOf(dicts.createDictData(1n, dataReq(type, '1')))).toBe(1_002_007_003);
    expect(await codeOf(dicts.createDictData(1n, dataReq(`missing_${suffix()}`, '1')))).toBe(1_002_006_001);

    await dicts.updateDictData(2n, dataReq(type, '1', { id: dataId, colorType: null, cssClass: null }));
    expect(await row('SELECT color_type, css_class, updater FROM system_dict_data WHERE id = ?', [String(dataId)])).toMatchObject({
      color_type: '',
      css_class: null,
      updater: '2',
    });

    expect(await codeOf(dicts.deleteDictType(typeId))).toBe(1_002_006_005);
    await dicts.updateDictType(1n, typeReq(`字典-${suffix()}`, type, { id: typeId, status: 1 }));
    expect(await codeOf(dicts.createDictData(1n, dataReq(type, '2')))).toBe(1_002_006_002);

    await dicts.deleteDictDataList(null, [dataId]);
    await dicts.deleteDictType(typeId);
    const deleted = await row(`SELECT ${bitSql('deleted')} AS deleted, deleted_time, updater FROM system_dict_type WHERE id = ?`, [String(typeId)]);
    expect(String(deleted.deleted)).toBe('1');
    expect(deleted.deleted_time).not.toBe('1970-01-01 00:00:00');
    expect(deleted.updater).toBe('1');
    expect(await codeOf(dicts.deleteDictTypeList([], true))).toBe('system');
  });

  it('精简列表按字典类型、sort 排序，只含开启的数据', async () => {
    const type = `it_${suffix()}`;
    await dicts.createDictType(1n, typeReq(`排序-${suffix()}`, type));
    await dicts.createDictData(1n, dataReq(type, 'b', { sort: 2 }));
    await dicts.createDictData(1n, dataReq(type, 'a', { sort: 1 }));
    await dicts.createDictData(1n, dataReq(type, 'c', { sort: 0, status: 1 }));
    const list = (await dicts.getDictDataList(0, null)).filter((d) => d.dictType === type);
    expect(list.map((d) => d.value)).toEqual(['a', 'b']);
    await expect(dicts.validateInDict(type, 3)).rejects.toThrow('必须在指定范围 [c, a, b]');
  });
});

describe('参数配置', () => {
  const configReq = (key: string, extra: Partial<ConfigSaveReqVO> = {}): ConfigSaveReqVO => ({
    id: null,
    category: 'it',
    name: `配置-${suffix()}`,
    key,
    value: 'v',
    visible: true,
    remark: null,
    ...extra,
  });

  it('创建固定为自定义类型、可写显式编号（PostgreSQL 由序列覆盖）、bit 列、系统内置不可删', async () => {
    const key = `it.${suffix()}`;
    const id = await configs.createConfig(1n, configReq(key, { visible: false }));
    const created = await row(`SELECT type, ${bitSql('visible')} AS visible FROM infra_config WHERE id = ?`, [String(id)]);
    expect([created.type, String(created.visible)]).toEqual([2, '0']);
    expect((await configs.getConfigByKey(key))?.visible).toBe(false);
    expect(await codeOf(configs.createConfig(1n, configReq(key)))).toBe(1_001_000_002);

    const explicit = 900_000_000n + BigInt(Number.parseInt(suffix(), 16) % 1_000_000);
    const creating = configs.createConfig(1n, configReq(`it.${suffix()}`, { id: explicit }));
    const explicitId = isSqlServer() ? null : await creating;
    if (isSqlServer()) {
      // 同 Java：自增列不接受显式主键（IDENTITY_INSERT 为 OFF），不写入
      await expect(creating).rejects.toMatchObject({ driverError: { number: 544 } });
      expect(await configs.getConfig(explicit)).toBeNull();
    } else if (isPostgres()) {
      // PostgreSQL 同 Java IdType.INPUT + @KeySequence：插入前取序列值覆盖请求里的编号
      expect(explicitId).not.toBe(explicit);
      expect(await configs.getConfig(explicit)).toBeNull();
    } else {
      expect(explicitId).toBe(explicit);
    }

    expect(await codeOf(configs.deleteConfig(null, 2n))).toBe(1_001_000_003);
    expect(await codeOf(configs.deleteConfigList(null, [2n, id], false))).toBe(1_001_000_003);
    expect(await codeOf(configs.deleteConfigList(null, [], true))).toBe('system');
    await configs.deleteConfigList(null, [id, 999_999_999_999n], false);
    expect(await configs.getConfig(id)).toBeNull();
  });

  it('get-value-by-key 的重复 key 按系统异常；分页按创建时间区间', async () => {
    const key = `it.dup.${suffix()}`;
    await configs.createConfig(1n, configReq(key));
    await insertId(
      db,
      "INSERT INTO infra_config (category, type, name, config_key, value, visible) VALUES ('it', 2, 'dup', ?, 'v', b'1')",
      [key],
    );
    expect(await codeOf(configs.getConfigByKey(key))).toBe('system');

    const page = await configs.getConfigPage({
      page: { pageNo: 1, pageSize: 10 },
      name: null,
      key,
      type: null,
      createTime: ['2000-01-01 00:00:00', '2000-01-02 00:00:00'],
    });
    expect(page.total).toBe(0n);
    const open = await configs.getConfigPage({ page: { pageNo: 1, pageSize: 10 }, name: null, key, type: 2, createTime: [null, null] });
    expect(open.total).toBe(2n);
  });
});
