import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import { CommonStatus } from '../framework/common/enums/common-status.js';
import type { ServiceException } from '../framework/common/exception/service-exception.js';
import { registeredRoutes } from '../framework/web/route.js';
import type { WebContext } from '../framework/web/web-context.js';
import { DictController } from './dict/dict.controller.js';
import { TenantController } from './tenant/tenant.controller.js';

/** 只提供 requiredString 的 WebContext 替身，缺参数时按真实实现的「请求参数缺失」抛出。 */
function ctxOf(params: Record<string, string>): WebContext {
  return {
    requiredString: (name: string) => {
      const value = params[name];
      if (value === undefined) {
        throw new Error(`missing ${name}`);
      }
      return value;
    },
  } as unknown as WebContext;
}

function withFields<T extends object>(prototype: T, fields: Record<string, unknown>): T {
  return Object.assign(Object.create(prototype) as T, fields);
}

describe('用户 App 的免登录接口（AppDictDataController、AppTenantController）', () => {
  it('路径不挂 /admin-api，@PermitAll；租户查询另外忽略租户', () => {
    const routes = registeredRoutes()
      .filter((route) => route.path === '/app-api/system/dict-data/type' || route.path === '/app-api/system/tenant/get-by-website')
      .map((route) => ({ method: route.method, path: route.path, access: route.access }));
    expect(routes).toEqual([
      { method: 'GET', path: '/app-api/system/dict-data/type', access: { permitAll: true } },
      { method: 'GET', path: '/app-api/system/tenant/get-by-website', access: { permitAll: true, tenantIgnore: true } },
    ]);
  });

  it('字典数据：只查启用的数据，响应 AppDictDataRespVO 的四个字段', async () => {
    const calls: unknown[][] = [];
    const controller = withFields(DictController.prototype, {
      dicts: {
        getDictDataList: (status: number | null, type: string | null) => {
          calls.push([status, type]);
          return Promise.resolve([
            { id: 3n, sort: 1, label: '开启', value: '0', dictType: 'common_status', status: 0, colorType: 'primary', cssClass: '', remark: null },
          ]);
        },
      },
    });
    const result = await controller.getAppDictDataListByType(ctxOf({ type: 'common_status' }));
    expect(calls).toEqual([[CommonStatus.ENABLE, 'common_status']]);
    expect(result).toEqual({ code: 0, data: [{ id: 3n, label: '开启', value: '0', dictType: 'common_status' }], msg: '' });
    await expect(controller.getAppDictDataListByType(ctxOf({}))).rejects.toThrow('missing type');
  });

  it('租户：域名格式不对报 400；不存在或停用为 null；否则只回 id、name', async () => {
    const tenants = new Map([
      ['a.example.com', { id: 5n, name: '甲', status: CommonStatus.ENABLE }],
      ['b.example.com:8080', { id: 6n, name: '乙', status: CommonStatus.DISABLE }],
    ]);
    const controller = withFields(TenantController.prototype, {
      tenants: { getTenantByWebsite: (website: string) => Promise.resolve(tenants.get(website) ?? null) },
    });
    expect(await controller.getAppTenantByWebsite(ctxOf({ website: 'a.example.com' }))).toEqual({
      code: 0,
      data: { id: 5n, name: '甲' },
      msg: '',
    });
    expect((await controller.getAppTenantByWebsite(ctxOf({ website: 'b.example.com:8080' }))).data).toBeNull();
    expect((await controller.getAppTenantByWebsite(ctxOf({ website: 'none.example.com' }))).data).toBeNull();
    const error = (await controller.getAppTenantByWebsite(ctxOf({ website: 'http://a.example.com' })).catch((e: unknown) => e)) as ServiceException;
    expect({ code: error.code, message: error.message }).toEqual({ code: 400, message: '请求参数不正确:网站域名格式不正确' });
  });
});
