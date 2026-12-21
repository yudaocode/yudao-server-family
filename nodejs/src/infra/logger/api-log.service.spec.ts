import { DataSource } from 'typeorm';
import { expect, it, vi } from 'vitest';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import { ApiLogRepository } from './api-log.repository.js';
import { ApiLogService } from './api-log.service.js';

it('访问日志保留请求用户但审计人为 NULL，错误日志取异常发生时的操作人', async () => {
  const db = new DataSource({ type: 'mysql' });
  const repository = new ApiLogRepository();
  const access = vi.spyOn(repository, 'insertAccessLog').mockResolvedValue(1n);
  const error = vi.spyOn(repository, 'insertErrorLog').mockResolvedValue(2n);
  const service = new ApiLogService(db, repository, new ZoneClock('Asia/Shanghai'));
  const request = {
    traceId: '',
    userId: 12n,
    userType: 2,
    tenantId: 1n,
    applicationName: 'yudao-server',
    requestMethod: 'GET',
    requestUrl: '/admin-api/system/user/get',
    requestParams: '{}',
    userIp: '127.0.0.1',
    userAgent: 'test',
  };
  const now = new Date();
  await service.createAccessLog({
    ...request,
    beginTime: now,
    endTime: now,
    operateModule: null,
    operateName: null,
    operateType: null,
    duration: 0,
    resultCode: 500,
    resultMsg: '系统异常',
  });
  expect(access.mock.calls[0]?.[1]).toMatchObject({ user_id: 12n, creator: null, updater: null });
  await service.createErrorLog({
    ...request,
    operator: 12n,
    exceptionTime: now,
    exceptionName: 'Error',
    exceptionMessage: '失败',
    exceptionRootCauseMessage: '失败',
    exceptionStackTrace: '',
    exceptionClassName: '',
    exceptionFileName: '',
    exceptionMethodName: '',
    exceptionLineNumber: 0,
  });
  expect(error.mock.calls[0]?.[1]).toMatchObject({ user_id: 12n, creator: '12', updater: '12' });
});
