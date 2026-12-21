/** R1-GLM-01：物理审计列 creator 改名，业务字段叫 creator。直接加载本轮生成物，核对真库和响应。 */
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { basename, join } from 'node:path';

import ExcelJS from 'exceljs';
import type { Response } from 'express';
import type { DataSource } from 'typeorm';
import { expect, it } from 'vitest';

import { lookupRoute } from '../../src/framework/apilog/routes.js';
import type { PageResult } from '../../src/framework/common/pojo/page-result.js';
import { TenantScope } from '../../src/framework/tenant/tenant-scope.js';
import { registeredRoutes } from '../../src/framework/web/route.js';
import type { WebContext } from '../../src/framework/web/web-context.js';
import { dictUtils, fakeCtx, fakeResponse } from '../support/excel-wire.js';
import { execute, type GenColumnInput } from '../../src/infra/codegen/engine/engine.js';
import { clock, connect, disconnect, exec, isPostgres, suffix } from './support.js';

type Values = { id: bigint | null; creator: string; normalPrice: string };

interface AliasService {
  createAlias(ts: TenantScope, operator: bigint, req: Values): Promise<bigint>;
  updateAlias(ts: TenantScope, operator: bigint, req: Values): Promise<void>;
  getAlias(ts: TenantScope, id: bigint): Promise<unknown>;
  getAliasPage(ts: TenantScope, req: { page: { pageNo: number; pageSize: number }; creator: string; normalPrice: string | null }): Promise<PageResult<unknown>>;
}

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

async function generate(directory: string, tableName: string, db: DataSource) {
  const table = {
    tableName, moduleName: 'shop', businessName: 'alias', className: 'ShopAlias', classComment: '别名',
    scene: 1, templateType: 1, frontType: 20, parentMenuId: null,
  };
  const columns = [column('id', 'id'), column('creator', 'auditCreator'), column('v_one', 'creator'), column('v_dollar', 'normalPrice')];
  await mkdir(directory);
  for (const file of execute(isPostgres() ? 'POSTGRE_SQL' : 'MYSQL', table, columns)) {
    if (file.path.startsWith('nodejs/src/')) {
      await writeFile(join(directory, basename(file.path)), file.code);
    }
  }
  const { AliasRepository } = await import(join(directory, 'alias.repository.ts')) as { AliasRepository: new () => unknown };
  const { AliasService } = await import(join(directory, 'alias.service.ts')) as {
    AliasService: new (source: DataSource, repository: unknown, zone: typeof clock) => AliasService;
  };
  const { aliasResp } = await import(join(directory, 'alias.dto.ts')) as { aliasResp: (row: unknown) => unknown };
  const { AliasController } = await import(join(directory, 'alias.controller.ts')) as {
    AliasController: new (service: AliasService, dicts: typeof dictUtils, zone: typeof clock) => {
      exportAliasExcel(ctx: WebContext, response: Response): Promise<void>;
    };
  };
  const service = new AliasService(db, new AliasRepository(), clock);
  return { service, aliasResp, controller: new AliasController(service, dictUtils, clock) };
}

it('生成的业务别名独立于审计字段，创建、修改、详情与分页都按物理列读写', async () => {
  const table = `it_alias_${suffix()}`;
  const directory = await mkdtemp(join(process.cwd(), 'src', 'zz-alias-'));
  const resources = await connect();
  const db = resources.dataSource;
  try {
    const key = isPostgres() ? 'BIGINT PRIMARY KEY' : 'BIGINT AUTO_INCREMENT PRIMARY KEY';
    const deleted = isPostgres() ? 'SMALLINT' : 'BIT(1)';
    await db.query(`CREATE TABLE ${table} (id ${key}, v_one VARCHAR(32), v_dollar VARCHAR(32), tenant_id BIGINT NOT NULL,
      creator VARCHAR(32), updater VARCHAR(32), create_time TIMESTAMP, update_time TIMESTAMP, deleted ${deleted} NOT NULL DEFAULT 0)`);
    if (isPostgres()) {
      await db.query(`CREATE SEQUENCE ${table}_seq OWNED BY ${table}.id`);
    }
    const { service, aliasResp, controller } = await generate(join(directory, 'alias'), table, db);
    const tenant = TenantScope.of(1n);
    const id = await service.createAlias(tenant, 42n, { id: null, creator: 'business', normalPrice: 'ordinary' });
    const check = async (creator: string, normalPrice: string) => {
      expect(await exec(db, `SELECT creator, v_one, v_dollar FROM ${table} WHERE id = ?`, [String(id)])).toEqual([
        { creator: '42', v_one: creator, v_dollar: normalPrice },
      ]);
      const expected = { id, creator, normalPrice, auditCreator: '42' };
      expect(aliasResp(await service.getAlias(tenant, id))).toEqual(expected);
      const page = { pageNo: 1, pageSize: 10 };
      const result = await service.getAliasPage(tenant, { page, creator, normalPrice: null });
      expect(result.list.map(aliasResp)).toEqual([expected]);
      expect(result.total).toBe(1n);
      expect(await service.getAliasPage(tenant, { page, creator: 'missing', normalPrice: null })).toEqual({ list: [], total: 0n });
      expect(await service.getAlias(TenantScope.of(2n), id)).toBeNull();
    };
    await check('business', 'ordinary');
    await service.updateAlias(tenant, 43n, { id, creator: 'after', normalPrice: 'updated' });
    await check('after', 'updated');
    const path = '/admin-api/shop/alias/export-excel';
    expect(registeredRoutes().find((route) => route.path === path)?.access.permissions).toEqual(['shop:alias:export']);
    expect(lookupRoute('GET', path)).toMatchObject({ operateType: 5, name: '导出别名 Excel' });
    const exportRows = async (scope: TenantScope, params: Record<string, string>) => {
      const context = fakeCtx([], params);
      context.tenantScope = async () => scope;
      const out = fakeResponse();
      await controller.exportAliasExcel(context, out.response);
      expect(out.statusCode).toBe(200);
      const workbook = new ExcelJS.Workbook();
      await workbook.xlsx.load(out.body as unknown as Parameters<typeof workbook.xlsx.load>[0]);
      return workbook.worksheets[0]!.getSheetValues().slice(1);
    };
    await service.createAlias(tenant, 88n, { id: null, creator: 'second', normalPrice: 'other' });
    expect(await exportRows(tenant, { pageSize: '1' })).toHaveLength(3);
    const filtered = await exportRows(tenant, { creator: 'after' });
    expect(filtered).toHaveLength(2);
    expect(filtered[1]).toEqual([undefined, String(id), '42', 'after', 'updated']);
    expect(await exportRows(TenantScope.of(2n), {})).toHaveLength(1);
    await expect(exportRows(tenant, { pageNo: '0' })).rejects.toThrow('请求参数不正确');
  } finally {
    await rm(directory, { recursive: true, force: true });
    await disconnect(resources);
  }
});
