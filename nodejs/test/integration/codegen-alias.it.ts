/** R1-GLM-01：物理审计列 creator 改名，业务字段叫 creator。直接加载本轮生成物，核对真库和响应。 */
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { basename, join } from 'node:path';

import type { INestApplication, Type } from '@nestjs/common';
import ExcelJS from 'exceljs';
import type { DataSource } from 'typeorm';
import { expect, it } from 'vitest';

import { lookupRoute } from '../../src/framework/apilog/routes.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { registeredRoutes } from '../../src/framework/web/route.js';
import { execute, type GenColumnInput } from '../../src/infra/codegen/engine/engine.js';
import { OAuth2TokenService } from '../../src/system/oauth2/oauth2-token.service.js';
import { startHttpApp } from './http-app.js';
import { connect, createTenant, createUser, disconnect, exec, insertId, isPostgres, isSqlServer, suffix } from './support.js';

function column(columnName: string, javaField: string): GenColumnInput {
  const primaryKey = columnName === 'id';
  const business = columnName.startsWith('v_');
  return {
    columnName, javaField, primaryKey, columnComment: columnName,
    javaType: primaryKey ? 'Long' : 'String', dictType: '', htmlType: 'input',
    listOperationCondition: '=', nullable: !primaryKey,
    createOperation: business, updateOperation: business || primaryKey, listOperation: business, listOperationResult: true,
  };
}

async function generate(directory: string, tableName: string) {
  const table = {
    tableName, moduleName: 'shop', businessName: 'alias', className: 'ShopAlias', classComment: '别名',
    scene: 1, templateType: 1, frontType: 20, parentMenuId: null,
  };
  const columns = [column('id', 'id'), column('creator', 'auditCreator'), column('v_one', 'creator'), column('v_dollar', 'normalPrice')];
  await mkdir(directory);
  for (const file of execute(isPostgres() ? 'POSTGRE_SQL' : isSqlServer() ? 'SQL_SERVER' : 'MYSQL', table, columns)) {
    if (file.path.startsWith('nodejs/src/')) {
      await writeFile(join(directory, basename(file.path)), file.code);
    }
  }
  const { AliasModule } = await import(join(directory, 'alias.module.ts')) as { AliasModule: Type<unknown> };
  return AliasModule;
}

function adminRole(db: DataSource, tenant: bigint): Promise<bigint> {
  return insertId(
    db,
    "INSERT INTO system_role (name, code, sort, data_scope, data_scope_dept_ids, status, type, tenant_id) VALUES ('it', 'super_admin', 1, 1, '', 0, 2, ?)",
    [String(tenant)],
  );
}

async function account(db: DataSource, app: INestApplication, tenant: bigint, role: bigint | null) {
  const user = await createUser(db, tenant, `u${suffix()}`, 'pass1234');
  if (role !== null) {
    await insertId(db, 'INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES (?, ?, ?)', [String(user), String(role), String(tenant)]);
  }
  const token = await app.get(OAuth2TokenService).createAccessToken(TenantScope.of(tenant), user, 2, 'default', null);
  const headers = { 'tenant-id': String(tenant), authorization: `Bearer ${token.accessToken}`, 'content-type': 'application/json' };
  const origin = await app.getUrl();
  const request = (path: string, method = 'GET', body?: object) =>
    fetch(`${origin}/admin-api/shop/alias/${path}`, { method, headers, body: JSON.stringify(body) });
  const json = async (path: string, method?: string, body?: object) => {
    const response = await request(path, method, body);
    expect(response.status).toBe(200);
    return await response.json() as { code: number; data: unknown };
  };
  const exportRows = async (query: string) => {
    const response = await request(`export-excel${query}`);
    expect(response.status).toBe(200);
    const workbook = new ExcelJS.Workbook();
    await workbook.xlsx.load(await response.arrayBuffer());
    return workbook.worksheets[0]!.getSheetValues().slice(1);
  };
  return { user, json, exportRows };
}

it('生成的业务别名独立于审计字段，创建、修改、详情与分页都按物理列读写', async () => {
  const table = `it_alias_${suffix()}`;
  const directory = await mkdtemp(join(process.cwd(), 'src', 'zz-alias-'));
  const resources = await connect();
  const db = resources.dataSource;
  let app: INestApplication | undefined;
  try {
    const key = isPostgres() ? 'BIGINT PRIMARY KEY' : `BIGINT ${isSqlServer() ? 'IDENTITY' : 'AUTO_INCREMENT'} PRIMARY KEY`;
    const deleted = isPostgres() ? 'SMALLINT' : isSqlServer() ? 'BIT' : 'BIT(1)';
    // SQL Server 的 TIMESTAMP 是行版本号
    const time = isSqlServer() ? 'DATETIME2' : 'TIMESTAMP';
    await db.query(`CREATE TABLE ${table} (id ${key}, v_one VARCHAR(32), v_dollar VARCHAR(32), tenant_id BIGINT NOT NULL,
      creator VARCHAR(32), updater VARCHAR(32), create_time ${time}, update_time ${time}, deleted ${deleted} NOT NULL DEFAULT 0)`);
    if (isPostgres()) {
      await db.query(`CREATE SEQUENCE ${table}_seq OWNED BY ${table}.id`);
    }
    const module = await generate(join(directory, 'alias'), table);
    app = await startHttpApp(resources, module);
    const tenant = await createTenant(db, `alias-a-${suffix()}`);
    const role = await adminRole(db, tenant);
    const admin = await account(db, app, tenant, role);
    const editor = await account(db, app, tenant, role);
    const otherTenant = await createTenant(db, `alias-b-${suffix()}`);
    const other = await account(db, app, otherTenant, await adminRole(db, otherTenant));
    const denied = await account(db, app, tenant, null);
    const created = await admin.json('create', 'POST', { creator: 'business', normalPrice: 'ordinary' });
    expect(created.code).toBe(0);
    const id = created.data;
    const auditCreator = String(admin.user);
    const check = async (creator: string, normalPrice: string) => {
      expect(await exec(db, `SELECT creator, v_one, v_dollar FROM ${table} WHERE id = ?`, [String(id)])).toEqual([
        { creator: auditCreator, v_one: creator, v_dollar: normalPrice },
      ]);
      const expected = { id, creator, normalPrice, auditCreator };
      expect(await admin.json(`get?id=${id}`)).toMatchObject({ code: 0, data: expected });
      expect(await admin.json(`page?creator=${creator}`)).toMatchObject({ code: 0, data: { list: [expected], total: 1 } });
      expect(await admin.json(`page?normalPrice=${normalPrice}`)).toMatchObject({ code: 0, data: { list: [expected], total: 1 } });
      expect(await admin.json('page?creator=missing')).toMatchObject({ code: 0, data: { list: [], total: 0 } });
      expect(await other.json(`get?id=${id}`)).toMatchObject({ code: 0, data: null });
    };
    await check('business', 'ordinary');
    expect(await editor.json('update', 'PUT', { id, creator: 'after', normalPrice: 'updated' })).toMatchObject({ code: 0, data: true });
    await check('after', 'updated');
    expect(await exec(db, `SELECT updater FROM ${table} WHERE id = ?`, [String(id)])).toEqual([{ updater: String(editor.user) }]);
    const path = '/admin-api/shop/alias/export-excel';
    expect(registeredRoutes().find((route) => route.path === path)?.access.permissions).toEqual(['shop:alias:export']);
    expect(lookupRoute('GET', path)).toMatchObject({ operateType: 5, name: '导出别名 Excel' });
    expect((await admin.json('create', 'POST', { creator: 'second', normalPrice: 'other' })).code).toBe(0);
    expect(await admin.exportRows('?pageSize=1')).toHaveLength(3);
    const filtered = await admin.exportRows('?creator=after');
    expect(filtered).toHaveLength(2);
    expect(filtered[1]).toEqual([undefined, String(id), auditCreator, 'after', 'updated']);
    expect(await other.exportRows('')).toHaveLength(1);
    expect((await denied.json('export-excel')).code).toBe(403);
    expect((await admin.json('export-excel?pageNo=0')).code).toBe(400);
  } finally {
    await app?.close();
    await rm(directory, { recursive: true, force: true });
    await disconnect(resources);
  }
});
