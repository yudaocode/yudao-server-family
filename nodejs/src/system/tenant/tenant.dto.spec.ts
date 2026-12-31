import { describe, expect, it } from 'vitest';

import { validateDto } from '../../framework/web/binding/dto.js';
import { TenantSaveReqVO } from './tenant.dto.js';

function req(contactMobile: string | null): TenantSaveReqVO {
  const value = new TenantSaveReqVO();
  value.id = 1n;
  value.name = '租户';
  value.contactName = '联系人';
  value.contactMobile = contactMobile;
  value.status = 0;
  value.websites = null;
  value.packageId = 1n;
  value.expireTime = '2027-01-01 00:00:00';
  value.accountCount = 10;
  value.username = null;
  value.password = null;
  return value;
}

describe('TenantSaveReqVO', () => {
  it('matches Java contactMobile pattern', () => {
    expect(() => validateDto(req(null))).not.toThrow();
    expect(() => validateDto(req(''))).not.toThrow();
    expect(() => validateDto(req('13800138000'))).not.toThrow();
    expect(() => validateDto(req('1380013800'))).toThrow('联系手机必须是 11 位数字');
    expect(() => validateDto(req('13800138000x'))).toThrow('联系手机必须是 11 位数字');
  });
});
