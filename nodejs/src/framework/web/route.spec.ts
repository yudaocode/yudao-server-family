import { describe, expect, it } from 'vitest';

import { obtainAuthorization } from '../security/login-user.js';
import { antMatch } from './route.js';

describe('antMatch', () => {
  it('按段匹配，路径变量匹配一个非空段，尾随斜杠需一致', () => {
    expect(antMatch('/admin-api/system/tenant/get-id-by-name', '/admin-api/system/tenant/get-id-by-name')).toBe(true);
    expect(antMatch('/admin-api/infra/file/:configId/get/*path', '/admin-api/infra/file/1/get/a/b.png')).toBe(true);
    expect(antMatch('/admin-api/system/user/:id', '/admin-api/system/user/')).toBe(false);
    expect(antMatch('/admin-api/system/auth/login', '/admin-api/system/auth/login/')).toBe(false);
  });
});

describe('obtainAuthorization', () => {
  it('请求头优先，Bearer 区分大小写，取其后部分并 trim', () => {
    expect(obtainAuthorization('Bearer  abc ', 'param')).toBe('abc');
    expect(obtainAuthorization('bearer abc', '')).toBe('bearer abc');
    expect(obtainAuthorization('', 'tok')).toBe('tok');
    expect(obtainAuthorization('', '   ')).toBe('');
  });
});
