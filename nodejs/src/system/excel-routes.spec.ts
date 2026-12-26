import 'reflect-metadata';

import type { Request } from 'express';
import { describe, expect, it } from 'vitest';

import {
  type Call,
  clock,
  DATA_SCOPE,
  describeExportCases,
  dictUtils,
  type ExportCase,
  fakeCtx,
  fakeResponse,
  fakeService,
  routeLines,
  TENANT_SCOPE,
} from '../../test/support/excel-wire.js';
import { SystemError } from '../framework/common/exception/service-exception.js';
import { JavaValue } from '../framework/common/util/json/json-value.js';
import { contentDisposition, EXCEL_CONTENT_TYPE } from '../framework/excel/excel-writer.js';
import { initRequestState } from '../framework/web/request-state.js';
import { DictController } from './dict/dict.controller.js';
import { LoginLogController } from './logger/login-log.controller.js';
import { OperateLogController } from './logger/operate-log.controller.js';
import { PostController } from './post/post.controller.js';
import { RoleController } from './role/role.controller.js';
import { SmsLogController, SmsTemplateController } from './sms/sms.controller.js';
import { TenantController } from './tenant/tenant.controller.js';
import { UserController } from './user/user.controller.js';
import type { UserImportExcelVO } from './user/user.excel.js';

function user(calls: Call[]): UserController {
  return new UserController(fakeService(calls), fakeService([]), fakeService([]), dictUtils, clock);
}

const CASES: readonly ExportCase[] = [
  {
    route: '/system/dict-type/export-excel',
    permission: 'system:dict:query',
    handler: 'exportDictTypeExcel',
    fileName: '字典类型.xls',
    service: 'getDictTypePage',
    make: (calls) => new DictController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/system/dict-data/export-excel',
    permission: 'system:dict:export',
    handler: 'exportDictDataExcel',
    fileName: '字典数据.xls',
    service: 'getDictDataPage',
    make: (calls) => new DictController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/system/post/export-excel',
    permission: 'system:post:export',
    handler: 'exportPost',
    fileName: '岗位数据.xls',
    service: 'getPostPage',
    make: (calls) => new PostController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/system/role/export-excel',
    permission: 'system:role:export',
    handler: 'exportRole',
    fileName: '角色数据.xls',
    service: 'getRolePage',
    make: (calls) => new RoleController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/system/tenant/export-excel',
    permission: 'system:tenant:export',
    handler: 'exportTenantExcel',
    fileName: '租户.xls',
    service: 'getTenantPage',
    make: (calls) => new TenantController(fakeService([]), fakeService(calls), dictUtils, clock),
  },
  {
    route: '/system/login-log/export-excel',
    permission: 'system:login-log:export',
    handler: 'exportLoginLog',
    fileName: '登录日志.xls',
    service: 'getLoginLogPage',
    make: (calls) => new LoginLogController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/system/operate-log/export-excel',
    permission: 'system:operate-log:export',
    handler: 'exportOperateLog',
    fileName: '操作日志.xls',
    service: 'getOperateLogPage',
    make: (calls) => new OperateLogController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/system/sms-template/export-excel',
    permission: 'system:sms-template:export',
    handler: 'exportSmsTemplateExcel',
    fileName: '短信模板.xls',
    service: 'getSmsTemplatePage',
    make: (calls) => new SmsTemplateController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/system/sms-log/export-excel',
    permission: 'system:sms-log:export',
    handler: 'exportSmsLogExcel',
    fileName: '短信日志.xls',
    service: 'getSmsLogPage',
    make: (calls) => new SmsLogController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/system/user/export-excel',
    permission: 'system:user:export',
    handler: 'exportUserList',
    fileName: '用户数据.xls',
    service: 'getUserPage',
    make: (calls) => user(calls),
  },
];

describeExportCases('system Excel 导出路由（对照 Java Controller）', CASES);

describe('角色导出', () => {
  it('分页接口不校验页码，导出（@Validated）要校验', async () => {
    const calls: Call[] = [];
    const controller = new RoleController(fakeService(calls), dictUtils, clock);
    await expect(controller.getRolePage(fakeCtx(calls, { pageNo: '0' }))).resolves.toBeDefined();
    await expect(controller.exportRole(fakeCtx(calls, { pageNo: '0' }), fakeResponse().response)).rejects.toThrow('页码最小值为 1');
  });
});

describe('用户导出与导入路由', () => {
  it('方法、路径与权限码', () => {
    expect(routeLines('/system/user/get-import-template')).toEqual(['GET /system/user/get-import-template ']); // 只要求登录
    expect(routeLines('/system/user/import')).toEqual(['POST /system/user/import system:user:import']);
  });

  it('用户导出按数据权限取部门，查询条件（deptId、roleId）原样传入', async () => {
    const calls: Call[] = [];
    const out = fakeResponse();
    await user(calls).exportUserList(fakeCtx(calls, { deptId: '100', roleId: '2', username: 'a' }), out.response);
    expect(calls.map(([name]) => name)).toEqual(['authorize', 'authorize', 'getUserPage', 'deptMap']);
    const [ts, ds, query] = calls[2]![1] as [unknown, unknown, { deptId: bigint; roleId: bigint; username: string }];
    expect(ts).toBe(TENANT_SCOPE);
    expect(ds).toBe(DATA_SCOPE);
    expect(query).toMatchObject({ deptId: 100n, roleId: 2n, username: 'a' });
  });

  it('导入模板：只下载，不查数据', async () => {
    const calls: Call[] = [];
    const out = fakeResponse();
    await user(calls).importTemplate(out.response);
    expect(calls).toEqual([]);
    expect(out.statusCode).toBe(200);
    expect(out.headers).toEqual({
      'Content-Type': EXCEL_CONTENT_TYPE,
      'Content-Disposition': contentDisposition('用户导入模板.xls'),
    });
    expect((out.body as Buffer).subarray(0, 2).toString('latin1')).toBe('PK');
  });

  describe('导入', () => {
    function request(contentType: string | undefined, bytes: Buffer): Request {
      const headers: Record<string, string> = contentType === undefined ? {} : { 'content-type': contentType, 'content-length': String(bytes.length) };
      const req = { headers } as unknown as Request;
      initRequestState(req, {
        tenantId: null,
        tenantIgnore: false,
        loginUser: null,
        backend: undefined as never,
        pendingPermissions: null,
        body: { bytes, overflow: false },
        formParams: null,
      });
      return req;
    }

    function multipartRequest(file: Buffer | null): Request {
      const boundary = 'XBOUNDARY';
      const bytes =
        file === null
          ? Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="other"\r\n\r\nv\r\n--${boundary}--\r\n`)
          : Buffer.concat([
              Buffer.from(
                `--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="users.xlsx"\r\nContent-Type: application/octet-stream\r\n\r\n`,
              ),
              file,
              Buffer.from(`\r\n--${boundary}--\r\n`),
            ]);
      return request(`multipart/form-data; boundary=${boundary}`, bytes);
    }

    function controllerWith(calls: Call[], result: unknown): UserController {
      const imports = {
        importUserList: (...args: unknown[]) => {
          calls.push(['importUserList', args]);
          return Promise.resolve(result);
        },
      };
      return new UserController(fakeService([]), fakeService([]), imports as never, dictUtils, clock);
    }

    async function templateBytes(): Promise<Buffer> {
      const out = fakeResponse();
      await user([]).importTemplate(out.response);
      return out.body as Buffer;
    }

    it.each([
      ['只有文本部件', () => multipartRequest(null)],
      ['file 没有文件名', () => request('multipart/form-data; boundary=b', Buffer.from('--b\r\nContent-Disposition: form-data; name="file"\r\n\r\nx\r\n--b--\r\n'))],
      ['不是 multipart 请求', () => request(undefined, Buffer.alloc(0))],
    ])('没有 file 文件部件（%s）时按系统异常，先于 updateSupport 与权限，不导入', async (_name, build) => {
      const calls: Call[] = [];
      await expect(
        controllerWith(calls, null).importExcel(fakeCtx(calls, { updateSupport: 'bad' }), build(), fakeResponse().response),
      ).rejects.toBeInstanceOf(SystemError);
      expect(calls).toEqual([]);
    });

    // 文案取自 Spring 6.2.19 RequestParamMethodArgumentResolver 实跑
    it.each([
      [
        1,
        "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile",
        "Cannot convert value of type 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile' to required type 'java.lang.Boolean' for property 'updateSupport': PropertyEditor [org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value of type 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile'",
      ],
      [2, 'java.util.ArrayList', 'Failed to convert from type [java.util.ArrayList<?>] to type [@org.springframework.web.bind.annotation.RequestParam java.lang.Boolean] for value [[...]]'],
    ])('updateSupport 传成 %i 个文件时是类型错误，先于权限，同名文本不影响', async (count, type, cause) => {
      const part = (disposition: string): string => `--b\r\nContent-Disposition: form-data; ${disposition}\r\n\r\ntrue\r\n`;
      const body =
        part('name="file"; filename="a.csv"') + part('name="updateSupport"') + part('name="updateSupport"; filename="u.txt"').repeat(count) + '--b--\r\n';
      const calls: Call[] = [];
      await expect(
        controllerWith(calls, null).importExcel(
          fakeCtx(calls, { updateSupport: 'true' }),
          request('multipart/form-data; boundary=b', Buffer.from(body)),
          fakeResponse().response,
        ),
      ).rejects.toMatchObject({
        code: 400,
        message: `请求参数类型错误:Method parameter 'updateSupport': Failed to convert value of type '${type}' to required type 'java.lang.Boolean'; ${cause}`,
      });
      expect(calls).toEqual([]);
    });

    it('先鉴权，读 Excel 后导入（updateSupport 缺省 false），成功响应保持 failureUsernames 的顺序', async () => {
      // 用导入模板自身作为上传文件：两行示例数据
      const calls: Call[] = [];
      const result = {
        createUsernames: ['yunai'],
        updateUsernames: [],
        failureUsernames: JavaValue.object(
          new Map([
            ['10', JavaValue.string('第一')],
            ['2', JavaValue.string('第二')],
          ]),
        ),
      };
      const out = fakeResponse();
      await controllerWith(calls, result).importExcel(fakeCtx(calls), multipartRequest(await templateBytes()), out.response);
      expect(calls.map(([name]) => name)).toEqual(['authorize', 'authorize', 'importUserList']);
      const [operator, ts, ds, rows, updateSupport] = calls[2]![1] as [bigint, unknown, unknown, UserImportExcelVO[], boolean];
      expect(operator).toBe(7n);
      expect(ts).toBe(TENANT_SCOPE);
      expect(ds).toBe(DATA_SCOPE);
      expect(updateSupport).toBe(false);
      expect(rows.map((row) => row.username)).toEqual(['yunai', 'yuanma']);
      expect(rows[0]).toMatchObject({ nickname: '芋道', deptId: 1n, sex: 1, status: 0 });
      expect(out.statusCode).toBe(200);
      expect(out.body).toBe(
        '{"code":0,"data":{"createUsernames":["yunai"],"updateUsernames":[],"failureUsernames":{"10":"第一","2":"第二"}},"msg":""}',
      );
    });

    it('updateSupport=true 传给导入服务', async () => {
      const calls: Call[] = [];
      const result = { createUsernames: [], updateUsernames: [], failureUsernames: JavaValue.object(new Map()) };
      await controllerWith(calls, result).importExcel(
        fakeCtx(calls, { updateSupport: 'true' }),
        multipartRequest(await templateBytes()),
        fakeResponse().response,
      );
      expect(calls.at(-1)![1][4]).toBe(true);
    });

    it('CSV 文件按表头读取后导入；内容不匹配表头且没有数据行时传空列表', async () => {
      const result = { createUsernames: [], updateUsernames: [], failureUsernames: JavaValue.object(new Map()) };
      const importRows = async (content: string): Promise<unknown> => {
        const calls: Call[] = [];
        await controllerWith(calls, result).importExcel(fakeCtx(calls), multipartRequest(Buffer.from(content)), fakeResponse().response);
        return calls.at(-1)![1][3];
      };
      expect(await importRows('登录名称,部门编号\r\na1234,1\r\n')).toEqual([
        { username: 'a1234', nickname: null, deptId: 1n, email: null, mobile: null, sex: null, status: null },
      ]);
      expect(await importRows('not an excel')).toEqual([]);
    });

    it('损坏的 xlsx 在权限判定之后读取失败，不调用导入', async () => {
      const calls: Call[] = [];
      await expect(
        controllerWith(calls, null).importExcel(fakeCtx(calls), multipartRequest(Buffer.from('PK\x03\x04')), fakeResponse().response),
      ).rejects.toThrow();
      expect(calls.map(([name]) => name)).toEqual(['authorize', 'authorize']);
    });
  });
});
