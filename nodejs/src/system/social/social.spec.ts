import 'reflect-metadata';

import { createHash } from 'node:crypto';

import { describe, expect, it } from 'vitest';

import type { ServiceException } from '../../framework/common/exception/service-exception.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { validateDto } from '../../framework/web/binding/dto.js';
import { registeredRoutes } from '../../framework/web/route.js';
import { AuthSocialLoginReqVO, SocialClientSaveReqVO, SocialUserBindReqVO, socialUserBrief, socialUserResp } from './social.dto.js';
import type { SocialUserRow } from './social.repository.js';
import { clientFingerprint, clip, continuationKey, stateBinding } from './social.service.js';

import '../auth/auth.controller.js';
import './social-client.controller.js';
import './social-client-subscribe.controller.js';
import './social-user.controller.js';

function message(fn: () => void): string {
  try {
    fn();
  } catch (error) {
    return (error as ServiceException).message;
  }
  return 'ok';
}

function clientReq(overrides: Partial<Record<keyof SocialClientSaveReqVO, unknown>> = {}): SocialClientSaveReqVO {
  return Object.assign(new SocialClientSaveReqVO(), {
    id: null,
    name: 'n',
    socialType: 20,
    userType: 1,
    clientId: 'c',
    clientSecret: 's',
    agentId: null,
    publicKey: null,
    status: 0,
    ...overrides,
  });
}

describe('社交路由（对照 SocialClientController、SocialUserController、AuthController）', () => {
  it('方法、路径与权限', () => {
    const routes = registeredRoutes()
      .filter((route) => /\/admin-api\/system\/(social-|auth\/social)/.test(route.path))
      .map((route) => {
        const access = route.access.permitAll ? 'permitAll' : (route.access.permissions ?? []).join(',') || 'authenticated';
        return `${route.method} ${route.path.replace('/admin-api', '')} ${access}`;
      })
      .sort();
    expect(routes).toEqual(
      [
        'POST /system/social-user/bind authenticated',
        'DELETE /system/social-user/unbind authenticated',
        'GET /system/social-user/get-bind-list authenticated',
        'GET /system/social-user/get system:social-user:query',
        'GET /system/social-user/page system:social-user:query',
        'POST /system/social-client/create system:social-client:create',
        'PUT /system/social-client/update system:social-client:update',
        'DELETE /system/social-client/delete system:social-client:delete',
        'DELETE /system/social-client/delete-list system:social-client:delete',
        'GET /system/social-client/get system:social-client:query',
        'GET /system/social-client/page system:social-client:query',
        'POST /system/social-client/send-subscribe-message system:social-client:query',
        'GET /system/auth/social-auth-redirect permitAll',
        'POST /system/auth/social-login permitAll',
      ].sort(),
    );
  });
});

describe('请求校验（文案取自 Java VO）', () => {
  it('SocialClientSaveReqVO', () => {
    expect(message(() => validateDto(clientReq()))).toBe('ok');
    const cases: Array<[Partial<Record<keyof SocialClientSaveReqVO, unknown>>, string]> = [
      [{ name: null }, '应用名不能为空'],
      [{ socialType: null }, '社交平台的类型不能为空'],
      [{ socialType: 11 }, '必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]'],
      [{ userType: null }, '用户类型不能为空'],
      [{ userType: 3 }, '必须在指定范围 [1, 2]'],
      [{ clientId: null }, '客户端编号不能为空'],
      [{ clientSecret: null }, '客户端密钥不能为空'],
      [{ status: null }, '状态不能为空'],
      [{ status: 2 }, '必须在指定范围 [0, 1]'],
      [{ socialType: 30 }, 'agentId 不能为空'],
      [{ socialType: 30, agentId: '' }, 'agentId 不能为空'],
      [{ socialType: 40 }, 'publicKey 不能为空'],
    ];
    for (const [overrides, want] of cases) {
      expect(message(() => validateDto(clientReq(overrides))), JSON.stringify(overrides)).toBe(`请求参数不正确:${want}`);
    }
    expect(message(() => validateDto(clientReq({ socialType: 30, agentId: '1000' })))).toBe('ok');
  });

  it('SocialUserBindReqVO、AuthSocialLoginReqVO', () => {
    for (const Dto of [SocialUserBindReqVO, AuthSocialLoginReqVO]) {
      const req = (values: Record<string, unknown>) => Object.assign(new Dto(), { type: 20, code: 'c', state: 's', ...values });
      expect(message(() => validateDto(req({})))).toBe('ok');
      expect(message(() => validateDto(req({ type: null })))).toBe('请求参数不正确:社交平台的类型不能为空');
      expect(message(() => validateDto(req({ type: 21 })))).toBe('请求参数不正确:必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]');
      expect(message(() => validateDto(req({ code: '' })))).toBe('请求参数不正确:授权码不能为空');
      expect(message(() => validateDto(req({ state: null })))).toBe('请求参数不正确:state 不能为空');
      expect(message(() => validateDto(req({ code: 'c'.repeat(257) })))).toBe('请求参数不正确:授权码长度不能超过 256 个字符');
      expect(message(() => validateDto(req({ state: 's'.repeat(257) })))).toBe('请求参数不正确:state 长度不能超过 256 个字符');
      expect(message(() => validateDto(req({ code: '\u{1F600}'.repeat(256) })))).toBe('ok');
    }
  });
});

describe('辅助函数', () => {
  it('凭据指纹：长度前缀拼接的 SHA-256，只随凭据变化', () => {
    const row = { id: 7n, clientId: 'cid', clientSecret: 'sec', agentId: null, publicKey: null };
    const expected = createHash('sha256');
    for (const part of ['7', 'cid', 'sec', '', '']) {
      const length = Buffer.alloc(8);
      length.writeBigUInt64BE(BigInt(Buffer.byteLength(part)));
      expected.update(length).update(part);
    }
    expect(clientFingerprint(row)).toBe(expected.digest('hex'));
    expect(clientFingerprint({ ...row, clientSecret: 'sec2' })).not.toBe(clientFingerprint(row));
    // 长度前缀区分拼接边界
    expect(clientFingerprint({ ...row, clientId: 'cids', clientSecret: 'ec' })).not.toBe(clientFingerprint(row));
    expect(clientFingerprint({ ...row, agentId: '' })).toBe(clientFingerprint(row));
  });

  it('state 绑定与接续记录的键', () => {
    expect(stateBinding(TenantScope.of(1n), 2, 20, 7n)).toBe('1:2:20:7');
    expect(stateBinding(TenantScope.ignore('测试'), 2, 20, 7n)).toBe('0:2:20:7');
    const digest = createHash('sha256').update('code\nstate').digest('hex');
    expect(continuationKey(1n, 2, 20, 'code', 'state')).toBe(`social_auth_continuation:1:2:20:${digest}`);
  });

  it('按字符截断', () => {
    expect(clip('abc', 2)).toBe('ab');
    expect(clip('\u{1F600}\u{1F600}x', 2)).toBe('\u{1F600}\u{1F600}');
    expect(clip('中文', 32)).toBe('中文');
  });

  it('社交用户的返回不带可复用的授权材料', () => {
    const row: SocialUserRow = {
      id: 1n,
      type: 20,
      openid: 'o',
      token: 'TOKEN',
      rawTokenInfo: '{"accessToken":"AT","openId":"o"}',
      nickname: 'n',
      avatar: null,
      rawUserInfo: 'not json',
      code: 'CODE',
      state: 'STATE',
      createTime: new Date(0),
      updateTime: new Date(0),
    };
    expect(socialUserResp(row)).toMatchObject({ token: null, code: null, state: null, rawTokenInfo: '{"openId":"o"}', rawUserInfo: null });
    expect(socialUserBrief(row)).toEqual({
      id: 1n,
      type: 20,
      openid: 'o',
      token: null,
      rawTokenInfo: null,
      nickname: 'n',
      avatar: null,
      rawUserInfo: null,
      code: null,
      state: null,
      createTime: null,
      updateTime: null,
    });
  });
});
