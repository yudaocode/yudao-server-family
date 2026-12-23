/**
 * 角色、菜单与授权的真库集成：两租户隔离、角色操作日志（事务提交后写入）、数据范围部门的 JSON 列、角色菜单按租户套餐
 * 过滤、删除菜单与角色时清理授权。数据现场写入，名称带随机后缀。
 */
import type { DataSource } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { ServiceException, SystemError } from '../../src/framework/common/exception/service-exception.js';
import type { OperateLogRequest } from '../../src/framework/operatelog/operate-log.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { LongList } from '../../src/framework/web/binding/request-params.js';
import { DeptRepository } from '../../src/system/dept/dept.repository.js';
import { DeptService } from '../../src/system/dept/dept.service.js';
import { OperateLogService } from '../../src/system/logger/operate-log.service.js';
import { MenuRepository } from '../../src/system/menu/menu.repository.js';
import { MenuService } from '../../src/system/menu/menu.service.js';
import { type MenuSaveVO } from '../../src/system/menu/menu.dto.js';
import { type RoleSaveReqVO } from '../../src/system/role/role.dto.js';
import { PermissionRepository } from '../../src/system/grant/permission.repository.js';
import { PermissionService } from '../../src/system/grant/permission.service.js';
import { RoleRepository } from '../../src/system/role/role.repository.js';
import { RoleService } from '../../src/system/role/role.service.js';
import { UserRepository } from '../../src/system/user/user.repository.js';
import { clock, connect, createTenant, createUser, disconnect, exec, insertId, suffix } from './support.js';

type Resources = Awaited<ReturnType<typeof connect>>;

let resources: Resources;
let db: DataSource;
let permissions: PermissionService;
let roles: RoleService;
let menus: MenuService;
let logs: OperateLogService;
let tenantA: TenantScope;
let tenantB: TenantScope;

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

async function rows(sql: string, parameters: unknown[]): Promise<Array<Record<string, unknown>>> {
  return exec<Array<Record<string, unknown>>>(db, sql, parameters);
}

function operator(userId: bigint): OperateLogRequest {
  return { userId, userType: 2, method: 'POST', url: '/admin-api/system/role/create', userIp: '127.0.0.1', userAgent: 'it' };
}

function roleReq(name: string, code: string, extra: Partial<RoleSaveReqVO> = {}): RoleSaveReqVO {
  return { id: null, name, code, sort: 1, status: 0, remark: null, ...extra };
}

function menuReq(name: string, extra: Partial<MenuSaveVO> = {}): MenuSaveVO {
  return {
    id: null,
    name,
    permission: null,
    type: 1,
    sort: 1,
    parentId: 0n,
    path: `/it-${suffix()}`,
    icon: null,
    component: null,
    componentName: null,
    status: 0,
    visible: null,
    keepAlive: null,
    alwaysShow: null,
    ...extra,
  };
}

beforeAll(async () => {
  resources = await connect();
  db = resources.dataSource;
  const depts = new DeptService(db, new DeptRepository(), clock);
  permissions = new PermissionService(db, new PermissionRepository(), depts, new UserRepository(), clock);
  logs = new OperateLogService(db, clock);
  roles = new RoleService(db, new RoleRepository(), permissions, logs, clock);
  menus = new MenuService(db, new MenuRepository(), permissions, clock);
  tenantA = TenantScope.of(await createTenant(db, `it-pa-${suffix()}`));
  tenantB = TenantScope.of(await createTenant(db, `it-pb-${suffix()}`));
});

afterAll(async () => {
  await disconnect(resources);
});

describe('角色', () => {
  it('两租户隔离，查重只在本租户；创建、更新、删除各写一条操作日志', async () => {
    const tag = suffix();
    const op = operator(42n);
    const idA = await roles.createAdminRole(op, tenantA, roleReq(`r${tag}`, `c${tag}`));
    const idB = await roles.createAdminRole(op, tenantB, roleReq(`r${tag}`, `c${tag}`));
    expect(await codeOf(roles.createAdminRole(op, tenantA, roleReq(`r${tag}`, `x${tag}`)))).toBe(1_002_002_001);
    expect(await codeOf(roles.createAdminRole(op, tenantA, roleReq(`y${tag}`, 'super_admin')))).toBe(1_002_002_005);
    expect(await roles.getRole(tenantA, idB)).toBeNull();
    expect(await codeOf(roles.updateRole(op, tenantA, roleReq('z', 'z', { id: idB })))).toBe(1_002_002_000);

    await roles.updateRole(op, tenantA, roleReq(`r${tag}改`, `c${tag}`, { id: idA, sort: null, remark: '备注' }));
    const updated = await roles.getRole(tenantA, idA);
    expect(updated).toMatchObject({ name: `r${tag}改`, sort: 1, remark: '备注', type: 2, dataScope: 1, dataScopeDeptIds: null });
    await roles.deleteRole(op, tenantA, idA);
    expect(await roles.getRole(tenantA, idA)).toBeNull();
    expect(await roles.getRole(tenantB, idB)).not.toBeNull();

    const logged = await rows(
      'SELECT sub_type, action, user_id, tenant_id, creator, updater FROM system_operate_log WHERE type = ? AND biz_id = ? ORDER BY id',
      ['SYSTEM 角色', String(idA)],
    );
    expect(logged.map((log) => [log.creator, log.updater])).toEqual([['42', '42'], ['42', '42'], ['42', '42']]);
    expect(logged.map((log) => [log.sub_type, log.action, String(log.user_id), String(log.tenant_id)])).toEqual([
      ['创建角色', `创建了角色【r${tag}】`, '42', String(tenantA.id)],
      // 字段按属性名排序；sort 为 null 时不写库，但 mzt 的 _DIFF 比较的是请求对象，输出「删除了」
      [
        '更新角色',
        `更新了角色【r${tag}】: 【角色名称】从【r${tag}】修改为【r${tag}改】；【备注】从【空】修改为【备注】；删除了【显示顺序】：【1】`,
        '42',
        String(tenantA.id),
      ],
      ['删除角色', `删除了角色【r${tag}改】`, '42', String(tenantA.id)],
    ]);
    // 失败的创建不写日志；没有登录用户时也不写
    const anonymous = await roles.createAdminRole({ ...op, userId: null }, tenantA, roleReq(`a${tag}`, `a${tag}`));
    expect(await rows('SELECT id FROM system_operate_log WHERE biz_id = ? AND type = ?', [String(anonymous), 'SYSTEM 角色'])).toEqual([]);
  });

  it('数据范围部门按 HashSet 顺序写 JSON；null 不改该列；保留 null 成员；系统内置角色不可改', async () => {
    const tag = suffix();
    const id = await roles.createAdminRole(operator(1n), tenantA, roleReq(`d${tag}`, `d${tag}`));
    await roles.updateRoleDataScope(1n, tenantA, id, 2, [33n, 2n, 17n, 1n]);
    expect(await rows('SELECT data_scope, data_scope_dept_ids FROM system_role WHERE id = ?', [String(id)])).toEqual([
      { data_scope: 2, data_scope_dept_ids: '[33,17,1,2]' },
    ]);
    await roles.updateRoleDataScope(1n, tenantA, id, 4, null);
    expect((await roles.getRole(tenantA, id))?.dataScopeDeptIds).toEqual([33n, 17n, 1n, 2n]);
    await roles.updateRoleDataScope(1n, tenantA, id, 2, [null]);
    expect(await rows('SELECT data_scope, data_scope_dept_ids FROM system_role WHERE id = ?', [String(id)])).toEqual([
      { data_scope: 2, data_scope_dept_ids: '[null]' },
    ]);
    expect((await roles.getRole(tenantA, id))?.dataScopeDeptIds).toEqual([null]);

    const systemId = await insertId(
      db,
      "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) VALUES (?, ?, 0, 1, '', 0, 1, ?)",
      [`s${tag}`, `s${tag}`, String(tenantA.id)],
    );
    expect(await codeOf(roles.updateRoleDataScope(1n, tenantA, systemId, 2, [null]))).toBe(1_002_002_003);
    expect(await codeOf(roles.deleteRoleList(null, tenantA, new LongList([id, systemId], -1)))).toBe(1_002_002_003);
    expect(await codeOf(roles.deleteRoleList(null, tenantA, new LongList([id], 1)))).toBe(1_002_002_000);
    expect(await roles.getRole(tenantA, id)).not.toBeNull();
  });
});

describe('菜单与授权', () => {
  it('角色菜单按租户套餐过滤；删除菜单、角色时清理授权；用户角色按差集', async () => {
    const tag = suffix();
    const dir = await menus.createMenu(1n, menuReq(`目录${tag}`));
    const button = await menus.createMenu(1n, menuReq(`按钮${tag}`, { type: 3, parentId: dir, path: '/x', icon: 'i' }));
    const outside = await menus.createMenu(1n, menuReq(`外${tag}`));
    expect(await menus.getMenu(button)).toMatchObject({ path: '', icon: '', component: '', componentName: '', visible: true });
    expect(await codeOf(menus.createMenu(1n, menuReq(`目录${tag}`)))).toBe(1_002_001_000);
    expect(await codeOf(menus.createMenu(1n, menuReq(`孙${tag}`, { parentId: button })))).toBe(1_002_001_005);
    expect(await codeOf(menus.deleteMenu(null, tenantA, dir))).toBe(1_002_001_004);

    // 租户 B 换成只含 dir、button 的套餐
    const pkg = await insertId(db, 'INSERT INTO system_tenant_package (name, status, menu_ids) VALUES (?, 0, ?)', [
      `it ${tag}`,
      `[${dir},${button}]`,
    ]);
    await exec(db, 'UPDATE system_tenant SET package_id = ? WHERE id = ?', [String(pkg), String(tenantB.id)]);

    const roleB = await roles.createAdminRole(operator(1n), tenantB, roleReq(`m${tag}`, `m${tag}`));
    await permissions.assignRoleMenuInTenant(tenantB, 1n, roleB, [dir, null, button, outside]);
    expect([...(await permissions.getRoleMenuIds(tenantB, roleB))].sort()).toEqual([dir, button].sort());
    expect(await codeOf(permissions.assignRoleMenuInTenant(tenantB, 1n, roleB, null))).toBe('system');

    const userB = await createUser(db, tenantB.id as bigint, `itp${tag}`, 'pass1234');
    const listed = await menus.getMenuListByTenant(tenantB, userB, tenantB.id as bigint, tag, null);
    expect(listed.map((menu) => menu.id)).toEqual([dir, button]);

    // 删除按钮时，租户 B 的角色菜单授权同时删除（system_role_menu 带租户，在租户 B 的作用域里删除）
    await menus.deleteMenu(null, tenantB, button);
    expect(await permissions.getRoleMenuIds(tenantB, roleB)).toEqual([dir]);
    expect(await codeOf(menus.deleteMenuList(null, tenantB, new LongList([outside], 1)))).toBe('system');
    expect(await menus.getMenu(outside)).not.toBeNull();

    await permissions.assignAdminUserRole(tenantB, 1n, userB, [roleB]);
    expect(await permissions.getUserRoleIds(tenantB, userB)).toEqual([roleB]);
    expect(await codeOf(permissions.assignAdminUserRole(tenantB, 1n, userB, [null]))).toBe('system');
    expect(await permissions.getUserRoleIds(tenantA, userB)).toEqual([]);

    await roles.deleteRole(operator(1n), tenantB, roleB);
    expect(await permissions.getUserRoleIds(tenantB, userB)).toEqual([]);
    expect(await rows("SELECT id FROM system_role_menu WHERE role_id = ? AND deleted = b'0'", [String(roleB)])).toEqual([]);
  });
});
