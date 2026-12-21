import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import {
  type Call,
  clock,
  describeExportCases,
  dictUtils,
  type ExportCase,
  fakeCtx,
  fakeResponse,
  fakeService,
} from '../../test/support/excel-wire.js';
import { ConfigController } from './config/config.controller.js';
import { JobController, JobLogController } from './job/job.controller.js';
import { ApiAccessLogController } from './logger/api-access-log.controller.js';
import { ApiErrorLogController } from './logger/api-error-log.controller.js';

const CASES: readonly ExportCase[] = [
  {
    route: '/infra/config/export-excel',
    permission: 'infra:config:export',
    handler: 'exportConfig',
    fileName: '参数配置.xls',
    service: 'getConfigPage',
    make: (calls) => new ConfigController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/infra/job/export-excel',
    permission: 'infra:job:export',
    handler: 'exportJobExcel',
    fileName: '定时任务.xls',
    service: 'getJobPage',
    make: (calls) => new JobController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/infra/job-log/export-excel',
    permission: 'infra:job:export',
    handler: 'exportJobLogExcel',
    fileName: '任务日志.xls',
    service: 'getJobLogPage',
    make: (calls) => new JobLogController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/infra/api-access-log/export-excel',
    permission: 'infra:api-access-log:export',
    handler: 'exportApiAccessLogExcel',
    fileName: 'API 访问日志.xls',
    service: 'getAccessLogPage',
    make: (calls) => new ApiAccessLogController(fakeService(calls), dictUtils, clock),
  },
  {
    route: '/infra/api-error-log/export-excel',
    permission: 'infra:api-error-log:export',
    handler: 'exportApiErrorLogExcel',
    fileName: 'API 错误日志.xls',
    service: 'getErrorLogPage',
    make: (calls) => new ApiErrorLogController(fakeService(calls), dictUtils, clock),
  },
];

// 参数配置的 ConfigPageReqVO 导出没有 @Valid，不做参数校验
describeExportCases('infra Excel 导出路由（对照 Java Controller）', CASES, ['/infra/config/export-excel']);

describe('参数配置导出', () => {
  it('没有校验：pageNo=0 照常导出，先鉴权再查数据', async () => {
    const calls: Call[] = [];
    const out = fakeResponse();
    const controller = new ConfigController(fakeService(calls), dictUtils, clock);
    await controller.exportConfig(fakeCtx(calls, { pageNo: '0' }), out.response);
    expect(calls.map(([name]) => name)).toEqual(['authorize', 'getConfigPage']);
    const query = calls[1]![1][0] as { page: { pageNo: number; pageSize: number } };
    expect(query.page).toEqual({ pageNo: 0, pageSize: -1 });
    expect(out.statusCode).toBe(200);
  });

  it('分页接口仍然校验页码', async () => {
    const calls: Call[] = [];
    const controller = new ConfigController(fakeService(calls), dictUtils, clock);
    await expect(controller.getConfigPage(fakeCtx(calls, { pageNo: '0' }))).rejects.toThrow('请求参数不正确');
    expect(calls).toEqual([]);
  });
});
