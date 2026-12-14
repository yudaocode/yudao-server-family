/**
 * 租户与租户套餐管理的真库集成：创建租户在一个事务里建租户管理员角色（套餐菜单）与管理员账号并回写联系人，提交后在
 * 新租户下写操作日志；配额不足时整体回滚；套餐换菜单传播到租户角色；换套餐；websites 与过期时间的写库格式。
 */
import type { DataSource } from 'typeorm';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { ServiceException } from '../../src/framework/exception/service-exception.js';
import type { OperateLogRequest } from '../../src/framework/operatelog/operate-log.js';
import { ConfigApi } from '../../src/infra/api/config.api.js';
import { ConfigRepository } from '../../src/infra/config/config.repository.js';
import { ConfigService } from '../../src/infra/config/config.service.js';
import { DeptRepository } from '../../src/system/dept/dept.repository.js';
import { DeptService } from '../../src/system/dept/dept.service.js';
import { DictRepository } from '../../src/system/dict/dict.repository.js';
import { DictService } from '../../src/system/dict/dict.service.js';
import { OperateLogService } from '../../src/system/logger/operate-log.service.js';
import { OAuth2ClientRepository } from '../../src/system/oauth2/oauth2-client.repository.js';
import { OAuth2ClientService } from '../../src/system/oauth2/oauth2-client.service.js';
import { OAuth2TokenRepository } from '../../src/system/oauth2/oauth2-token.repository.js';
import { OAuth2TokenService } from '../../src/system/oauth2/oauth2-token.service.js';
import { PermissionRepository } from '../../src/system/permission/permission.repository.js';
import { PermissionService } from '../../src/system/permission/permission.service.js';
import { RoleRepository } from '../../src/system/permission/role.repository.js';
import { RoleService } from '../../src/system/permission/role.service.js';
import { PostRepository } from '../../src/system/post/post.repository.js';
import { PostService } from '../../src/system/post/post.service.js';
import { TenantAdminRepository } from '../../src/system/tenant/tenant-admin.repository.js';
import { TenantAdminService } from '../../src/system/tenant/tenant-admin.service.js';
import { TenantPackageSaveReqVO, TenantSaveReqVO } from '../../src/system/tenant/tenant.dto.js';
import { TenantRepository } from '../../src/system/tenant/tenant.repository.js';
import { AdminUserRepository } from '../../src/system/user/admin-user.repository.js';
import { AdminUserService } from '../../src/system/user/admin-user.service.js';
import { UserRepository } from '../../src/system/user/user.repository.js';
import { UserService } from '../../src/system/user/user.service.js';
import { clock, connect, disconnect, suffix } from './support.js';

type Resources = Awaited<ReturnType<typeof connect>>;

let resources: Resources;
let db: DataSource;
let admin: TenantAdminService;

const op: OperateLogRequest = { userId: 1n, userType: 2, method: 'POST', url: '/admin-api/system/tenant/create', userIp: '127.0.0.1', userAgent: 'it' };

async function rows(sql: string, parameters: unknown[] = []): Promise<Array<Record<string, unknown>>> {
  return (await db.query(sql, parameters)) as Array<Record<string, unknown>>;
}

async function codeOf(action: Promise<unknown>): Promise<number | 'ok'> {
  try {
    await action;
    return 'ok';
  } catch (error) {
    if (error instanceof ServiceException) {
      return error.code;
    }
    throw error;
  }
}

async function createMenu(name: string): Promise<bigint> {
  const result = (await db.query(
    'INSERT INTO system_menu (name, permission, type, sort, parent_id, path, icon, status, visible, keep_alive, always_show) ' +
      "VALUES (?, ?, 3, 0, 0, '', '#', 0, b'1', b'1', b'1')",
    [name, `it:${name}`],
  )) as { insertId: number };
  return BigInt(result.insertId);
}

async function roleMenus(roleId: unknown): Promise<bigint[]> {
  const found = await rows("SELECT menu_id FROM system_role_menu WHERE role_id = ? AND deleted = b'0' ORDER BY menu_id", [String(roleId)]);
  return found.map((row) => BigInt(String(row.menu_id)));
}

function packageReq(id: bigint | null, name: string, menuIds: bigint[]): TenantPackageSaveReqVO {
  return Object.assign(new TenantPackageSaveReqVO(), { id, name, status: 0, remark: null, menuIds });
}

function tenantReq(extra: Partial<TenantSaveReqVO>): TenantSaveReqVO {
  return Object.assign(new TenantSaveReqVO(), {
    id: null,
    name: `it-tenant-${suffix()}`,
    contactName: '联系人',
    contactMobile: null,
    status: 0,
    websites: null,
    packageId: null,
    expireTime: new Date(Date.UTC(2099, 0, 1)),
    accountCount: 5,
    username: `itadm${suffix()}`,
    password: 'pass1234',
    ...extra,
  });
}

beforeAll(async () => {
  resources = await connect();
  db = resources.dataSource;
  const depts = new DeptService(db, new DeptRepository(), clock);
  const permissions = new PermissionService(db, new PermissionRepository(), depts, new UserRepository(), clock);
  const logs = new OperateLogService(db, clock);
  const roles = new RoleService(db, new RoleRepository(), permissions, logs, clock);
  const userService = new UserService(db, clock, new UserRepository());
  const tokens = new OAuth2TokenService(db, resources.redis, userService, new OAuth2ClientService(db, new OAuth2ClientRepository(), clock), new OAuth2TokenRepository(clock));
  const users = new AdminUserService(
    db,
    clock,
    new AdminUserRepository(),
    new TenantRepository(clock),
    depts,
    new PostService(db, new PostRepository(), clock),
    permissions,
    roles,
    new DictService(db, new DictRepository(), clock),
    logs,
    tokens,
    userService,
    new ConfigApi(new ConfigService(db, new ConfigRepository(), clock)),
  );
  admin = new TenantAdminService(db, new TenantAdminRepository(), roles, permissions, users, logs, clock);
});

afterAll(async () => {
  await disconnect(resources);
});

describe('创建租户', () => {
  it('一个事务里建租户、管理员角色与账号，提交后在新租户下写日志；websites、过期时间按 Java 的写库格式', async () => {
    const [menu1, menu2] = [await createMenu(`m1-${suffix()}`), await createMenu(`m2-${suffix()}`)];
    const packageId = await admin.createTenantPackage(1n, packageReq(null, `it-pkg-${suffix()}`, [menu2, menu1]));
    const req = tenantReq({ packageId, websites: ['a.it.test', null], contactMobile: '15601691300' });
    const tenantId = await admin.createTenant(op, req);

    const [tenant] = await rows('SELECT websites, expire_time, contact_mobile, contact_user_id, creator FROM system_tenant WHERE id = ?', [
      String(tenantId),
    ]);
    expect(tenant).toMatchObject({ websites: 'a.it.test,null', expire_time: '2099-01-01 08:00:00', contact_mobile: '15601691300', creator: '1' });
    const [user] = await rows('SELECT id, nickname, mobile FROM system_users WHERE tenant_id = ? AND username = ?', [String(tenantId), req.username]);
    expect(user).toMatchObject({ nickname: '联系人', mobile: '15601691300' });
    expect(String(tenant!.contact_user_id)).toBe(String(user!.id));
    const [role] = await rows("SELECT id, name, type, sort, remark FROM system_role WHERE tenant_id = ? AND code = 'tenant_admin'", [String(tenantId)]);
    expect(role).toMatchObject({ name: '租户管理员', type: 1, sort: 0, remark: '系统自动生成' });
    expect(await roleMenus(role!.id)).toEqual([menu1, menu2].sort((a, b) => (a < b ? -1 : 1)));
    const [userRole] = await rows("SELECT role_id FROM system_user_role WHERE user_id = ? AND deleted = b'0'", [String(user!.id)]);
    expect(String(userRole!.role_id)).toBe(String(role!.id));
    const logs = await rows('SELECT type, sub_type FROM system_operate_log WHERE tenant_id = ? ORDER BY id', [String(tenantId)]);
    expect(logs.map((row) => [row.type, row.sub_type])).toEqual([
      ['SYSTEM 角色', '创建角色'],
      ['SYSTEM 用户', '创建用户'],
    ]);
  });

  it('账号额度为 0 时整体回滚：不留租户、角色、用户与日志', async () => {
    const packageId = await admin.createTenantPackage(null, packageReq(null, `it-pkg-${suffix()}`, []));
    const [{ maxRole }] = (await rows('SELECT COALESCE(MAX(id), 0) AS maxRole FROM system_role')) as [{ maxRole: unknown }];
    const req = tenantReq({ packageId, accountCount: 0 });
    expect(await codeOf(admin.createTenant(op, req))).toBe(1_002_003_008);
    expect(await rows('SELECT id FROM system_tenant WHERE name = ?', [req.name])).toEqual([]);
    expect(await rows('SELECT id FROM system_users WHERE username = ?', [req.username])).toEqual([]);
    expect(await rows('SELECT id FROM system_role WHERE id > ?', [String(maxRole)])).toEqual([]);
  });
});

describe('套餐变更传播', () => {
  it('改套餐菜单：租户管理员换成套餐菜单，其它角色取交集；换套餐同样调整；被使用的套餐不能删除', async () => {
    const [m1, m2, m3] = [await createMenu(`p1-${suffix()}`), await createMenu(`p2-${suffix()}`), await createMenu(`p3-${suffix()}`)];
    const pkgName = `it-prop-${suffix()}`;
    const packageId = await admin.createTenantPackage(1n, packageReq(null, pkgName, [m1, m2]));
    const tenantId = await admin.createTenant(op, tenantReq({ packageId }));
    const [adminRole] = await rows("SELECT id FROM system_role WHERE tenant_id = ? AND code = 'tenant_admin'", [String(tenantId)]);
    const ordinary = (await db.query(
      "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) VALUES ('it', ?, 0, 1, '', 0, 2, ?)",
      [`it_ord_${suffix()}`, String(tenantId)],
    )) as { insertId: number };
    for (const menu of [m1, m2]) {
      await db.query('INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES (?, ?, ?)', [ordinary.insertId, String(menu), String(tenantId)]);
    }

    await admin.updateTenantPackage(1n, packageReq(packageId, pkgName, [m1, m3]));
    expect(await roleMenus(adminRole!.id)).toEqual([m1, m3]);
    expect(await roleMenus(ordinary.insertId)).toEqual([m1]);
    expect(await codeOf(admin.deleteTenantPackage(null, packageId))).toBe(1_002_016_001);

    // 换到只有 m2 的套餐
    const other = await admin.createTenantPackage(1n, packageReq(null, `it-other-${suffix()}`, [m2]));
    const [tenant] = await rows('SELECT name FROM system_tenant WHERE id = ?', [String(tenantId)]);
    await admin.updateTenant(1n, tenantReq({ id: tenantId, name: String(tenant!.name), packageId: other, username: null, password: null }));
    expect(await roleMenus(adminRole!.id)).toEqual([m2]);
    expect(await roleMenus(ordinary.insertId)).toEqual([]);
    expect(await codeOf(admin.deleteTenantPackage(null, packageId))).toBe('ok');
  });
});
