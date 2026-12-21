import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import type { ServiceException } from '../../framework/common/exception/service-exception.js';
import type { LoginUser } from '../../framework/security/login-user.js';
import { validateDto } from '../../framework/web/binding/dto.js';
import { registeredRoutes } from '../../framework/web/route.js';
import { OAuth2UserUpdateReqVO } from './oauth2-user.dto.js';
import { OAuth2UserService, requireScope } from './oauth2-user.service.js';

import './oauth2-open.controller.js';
import './oauth2-user.controller.js';

function message(fn: () => void): string {
  try {
    fn();
  } catch (error) {
    return (error as ServiceException).message;
  }
  return 'ok';
}

function loginUser(overrides: Partial<LoginUser> = {}): LoginUser {
  return {
    id: 1n,
    userType: 2,
    tenantId: 1n,
    scopes: ['user.read'],
    expiresTime: new Date(Date.now() + 60_000),
    info: {},
    visitTenantId: null,
    ...overrides,
  };
}

function updateReq(overrides: Partial<Record<keyof OAuth2UserUpdateReqVO, unknown>> = {}): OAuth2UserUpdateReqVO {
  return Object.assign(new OAuth2UserUpdateReqVO(), {
    nickname: '芋艿',
    email: 'a@iocoder.cn',
    mobile: '15601691300',
    sex: 1,
    ...overrides,
  });
}

describe('OAuth2 开放接口路由（对照 OAuth2OpenController、OAuth2UserController）', () => {
  it('方法、路径与访问级别', () => {
    const routes = registeredRoutes()
      .filter((route) => route.path.startsWith('/admin-api/system/oauth2/'))
      .map((route) => `${route.method} ${route.path.replace('/admin-api', '')}`)
      .sort();
    expect(routes).toEqual(
      [
        'POST /system/oauth2/token',
        'DELETE /system/oauth2/token',
        'POST /system/oauth2/check-token',
        'GET /system/oauth2/authorize',
        'POST /system/oauth2/authorize',
        'GET /system/oauth2/user/get',
        'PUT /system/oauth2/user/update',
      ].sort(),
    );
  });
});

describe('requireScope（@ss.hasScope）', () => {
  it('包含该 scope 通过，缺少、未登录时 403', () => {
    expect(message(() => requireScope(loginUser(), 'user.read'))).toBe('ok');
    expect(() => requireScope(loginUser(), 'user.write')).toThrow();
    expect(() => requireScope(null, 'user.read')).toThrow();
  });

  it('切换到其它租户访问时放行', () => {
    expect(message(() => requireScope(loginUser({ scopes: [], visitTenantId: 2n }), 'user.write'))).toBe('ok');
    expect(() => requireScope(loginUser({ scopes: [], visitTenantId: 1n }), 'user.write')).toThrow();
  });
});

describe('OAuth2UserUpdateReqVO 校验（文案取自 Java VO）', () => {
  it('各字段', () => {
    expect(message(() => validateDto(updateReq()))).toBe('ok');
    const cases: Array<[Partial<Record<keyof OAuth2UserUpdateReqVO, unknown>>, string]> = [
      [{ nickname: 'x'.repeat(31) }, '用户昵称长度不能超过 30 个字符'],
      [{ email: 'abc' }, '邮箱格式不正确'],
      [{ email: `${'a'.repeat(50)}@b.cn` }, '邮箱长度不能超过 50 个字符'],
      [{ mobile: '123' }, '手机号长度必须 11 位'],
    ];
    for (const [overrides, expected] of cases) {
      expect(message(() => validateDto(updateReq(overrides)))).toContain(expected);
    }
  });
});

describe('OAuth2UserService', () => {
  it('更新：转成个人资料更新，头像为 null', async () => {
    let received: Record<string, unknown> | null = null;
    const users = {
      updateUserProfile: (_ts: unknown, _ds: unknown, userId: bigint, profile: Record<string, unknown>) => {
        received = { userId, ...profile };
        return Promise.resolve();
      },
    };
    const service = new OAuth2UserService(users as never, {} as never, {} as never);
    await service.updateUserInfo({} as never, {} as never, 7n, updateReq());
    expect(received).toMatchObject({ userId: 7n, nickname: '芋艿', email: 'a@iocoder.cn', mobile: '15601691300', sex: 1, avatar: null });
  });

  it('查询：带部门与岗位；部门为空、没有岗位时为 null', async () => {
    const user = { id: 7n, username: 'u', nickname: 'n', email: 'e', mobile: 'm', sex: 1, avatar: 'a', deptId: 10n, postIds: [1n] };
    const service = new OAuth2UserService(
      { getUser: () => Promise.resolve(user) } as never,
      { getDept: () => Promise.resolve({ id: 10n, name: '研发部' }) } as never,
      { getPostList: () => Promise.resolve([{ id: 1n, name: '开发' }]) } as never,
    );
    const resp = await service.getUserInfo({} as never, {} as never, 7n);
    expect(resp.dept).toEqual({ id: 10n, name: '研发部' });
    expect(resp.posts).toEqual([{ id: 1n, name: '开发' }]);

    const bare = new OAuth2UserService(
      { getUser: () => Promise.resolve({ ...user, deptId: null, postIds: null }) } as never,
      {} as never,
      {} as never,
    );
    const bareResp = await bare.getUserInfo({} as never, {} as never, 7n);
    expect(bareResp.dept).toBeNull();
    expect(bareResp.posts).toBeNull();
  });

  it('查询：用户不存在按系统异常', async () => {
    const service = new OAuth2UserService({ getUser: () => Promise.resolve(null) } as never, {} as never, {} as never);
    await expect(service.getUserInfo({} as never, {} as never, 0n)).rejects.toThrow();
  });
});
