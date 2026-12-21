/** 导出、导入路由接线测试的共用替身：服务、WebContext、响应，以及每条导出路由共同的断言。 */
import type { Response } from 'express';
import { describe, expect, it } from 'vitest';

import type { DictDataItem, DictDataSource } from '../../src/framework/dict/dict-data-source.js';
import { DictFrameworkUtils } from '../../src/framework/dict/dict-framework-utils.js';
import { contentDisposition, EXCEL_CONTENT_TYPE } from '../../src/framework/excel/excel-writer.js';
import { optionalBool, type ParamSource, QueryBinder } from '../../src/framework/web/binding/request-params.js';
import { registeredRoutes } from '../../src/framework/web/route.js';
import type { WebContext } from '../../src/framework/web/web-context.js';

const DICTS: Record<string, readonly DictDataItem[]> = {
  system_user_sex: [
    { value: '1', label: '男' },
    { value: '2', label: '女' },
  ],
  common_status: [
    { value: '0', label: '开启' },
    { value: '1', label: '关闭' },
  ],
};
const dictSource: DictDataSource = { getDictDataList: (type) => Promise.resolve(DICTS[type] ?? []) };

export const dictUtils = new DictFrameworkUtils(dictSource);
export const clock = { format: (date: Date) => date.toISOString().replace('T', ' ').replace('Z', '') } as never;

export type Call = readonly [string, readonly unknown[]];

/** 任何方法都记录调用并返回空分页的服务替身。 */
export function fakeService(calls: Call[]): never {
  return new Proxy(
    {},
    {
      get: (_target, name) => {
        if (name === 'then' || typeof name === 'symbol') {
          return undefined;
        }
        return (...args: unknown[]) => {
          calls.push([name, args]);
          return Promise.resolve({ list: [], total: 0 });
        };
      },
    },
  ) as never;
}

export const TENANT_SCOPE = { tenantId: 1n } as never;
export const DATA_SCOPE = { ignore: true } as never;

/** 权限判定（authorize、tenantScope、dataScope）都记为 authorize；查询参数用真实的绑定器。 */
export function fakeCtx(calls: Call[], params: Record<string, string> = {}): WebContext {
  const source: ParamSource = {
    all: (name) => (params[name] === undefined ? [] : [params[name]]),
    raw: (name) => (params[name] === undefined ? [] : [params[name]]),
    names: () => Object.keys(params),
  };
  const authorize = (): Promise<void> => {
    calls.push(['authorize', []]);
    return Promise.resolve();
  };
  return {
    query: () => new QueryBinder(source),
    authorize,
    tenantScope: async () => {
      await authorize();
      return TENANT_SCOPE;
    },
    dataScope: async () => {
      await authorize();
      return DATA_SCOPE;
    },
    client: () => ({ ip: '127.0.0.1', userAgent: '', operator: 7n }),
    optionalBool: (name: string) => optionalBool(source, name),
  } as unknown as WebContext;
}

export interface FakeResponse {
  statusCode: number | null;
  readonly headers: Record<string, string>;
  body: Buffer | string | null;
  readonly response: Response;
}

export function fakeResponse(): FakeResponse {
  const out = { statusCode: null, headers: {}, body: null, response: undefined as never } as FakeResponse;
  const response = {
    status(code: number) {
      out.statusCode = code;
      return response;
    },
    setHeader(name: string, value: string) {
      out.headers[name] = value;
      return response;
    },
    type(value: string) {
      out.headers['Content-Type'] = value;
      return response;
    },
    send(body: string) {
      out.body = body;
      return response;
    },
    end(body: Buffer) {
      out.body = body;
      return response;
    },
  };
  (out as { response: Response }).response = response as unknown as Response;
  return out;
}

export interface ExportCase {
  readonly route: string;
  readonly permission: string;
  readonly handler: string;
  readonly fileName: string;
  /** 被调用的分页方法。 */
  readonly service: string;
  readonly make: (calls: Call[]) => object;
}

export function invoke(controller: object, handler: string, ...args: unknown[]): Promise<void> {
  return (controller as unknown as Record<string, (...a: unknown[]) => Promise<void>>)[handler]!(...args);
}

/** 已登记路由里 `GET {path}` 的访问描述：`方法 路径 权限码`；没有登记时为空数组。 */
export function routeLines(path: string): string[] {
  return registeredRoutes()
    .filter((route) => route.path === `/admin-api${path}`)
    .map((route) => `${route.method} ${path} ${(route.access.permissions ?? []).join(',')}`);
}

/**
 * 每条导出路由共同的断言：登记（方法、路径、权限码）、先鉴权再查数据、分页改成不分页、下载头原样写出、
 * 参数不合法时在鉴权与查询之前报错（`validated` 为假的路由除外）。
 */
export function describeExportCases(title: string, cases: readonly ExportCase[], skipInvalid: readonly string[] = []): void {
  describe(title, () => {
    it('方法、路径与权限码', () => {
      for (const item of cases) {
        expect(routeLines(item.route)).toEqual([`GET ${item.route} ${item.permission}`]);
      }
    });

    describe.each(cases)('$route', (item) => {
      it('先鉴权再查数据，分页参数改成不分页，下载头原样写出', async () => {
        const calls: Call[] = [];
        const out = fakeResponse();
        await invoke(item.make(calls), item.handler, fakeCtx(calls, { pageNo: '2', pageSize: '5' }), out.response);
        const names = calls.map(([name]) => name);
        expect(names[0]).toBe('authorize');
        expect(names).toContain(item.service);
        expect(names.indexOf('authorize')).toBeLessThan(names.indexOf(item.service));
        // pageSize 改成 PAGE_SIZE_NONE(-1)，pageNo 保持请求值
        const query = calls.find(([name]) => name === item.service)![1].at(-1) as { page: { pageNo: number; pageSize: number } };
        expect(query.page).toEqual({ pageNo: 2, pageSize: -1 });
        expect(out.statusCode).toBe(200);
        expect(out.headers).toEqual({
          'Content-Type': EXCEL_CONTENT_TYPE,
          'Content-Disposition': contentDisposition(item.fileName),
        });
        expect(Buffer.isBuffer(out.body)).toBe(true);
        expect((out.body as Buffer).subarray(0, 2).toString('latin1')).toBe('PK');
      });

      if (!skipInvalid.includes(item.route)) {
        it('参数不合法时在鉴权和查询之前报错', async () => {
          const calls: Call[] = [];
          const out = fakeResponse();
          await expect(invoke(item.make(calls), item.handler, fakeCtx(calls, { pageNo: '0' }), out.response)).rejects.toThrow('请求参数不正确');
          expect(calls).toEqual([]);
          expect(out.body).toBeNull();
        });
      }
    });
  });
}
