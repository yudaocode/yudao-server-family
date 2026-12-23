import { describe, expect, it } from 'vitest';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { OperateLogRequest } from '../../framework/operatelog/operate-log.js';
import { ErrorCodes } from '../enums/error-code.js';
import { RoleSaveReqVO } from './role.dto.js';
import { RoleService } from './role.service.js';

describe('RoleServiceImpl#validateRoleDuplicate', () => {
  it('标志按 StringUtils.hasText 判断：不换行空格不算空白，照常查重', async () => {
    const service = new (RoleService as unknown as new (...args: unknown[]) => RoleService)(
      { transaction: (work: (manager: unknown) => Promise<unknown>) => work({}) },
      {
        selectOne: (_m: unknown, _ts: unknown, _clock: unknown, column: string) => Promise.resolve(column === 'code' ? { id: 5n } : null),
      },
      {},
      {},
      new ZoneClock('Asia/Shanghai'),
    );
    const req = Object.assign(new RoleSaveReqVO(), { id: null, name: '角色', code: '\u00a0', sort: 1, status: 0, remark: null });
    await expect(service.createAdminRole({ userId: 1n } as OperateLogRequest, TenantScope.of(1n), req)).rejects.toMatchObject({
      code: ErrorCodes.ROLE_CODE_DUPLICATE.code,
    });
  });
});
