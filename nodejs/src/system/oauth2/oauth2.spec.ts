import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import type { ServiceException } from '../../framework/common/exception/service-exception.js';
import { validateDto } from '../../framework/web/binding/dto.js';
import { registeredRoutes } from '../../framework/web/route.js';
import { encodeList } from './oauth2-client.service.js';
import type { OAuth2ClientRow } from './oauth2-client.repository.js';
import { oauth2ClientResp, OAuth2ClientSaveReqVO } from './oauth2.dto.js';

import './oauth2-client.controller.js';
import './oauth2-token.controller.js';

function message(fn: () => void): string {
  try {
    fn();
  } catch (error) {
    return (error as ServiceException).message;
  }
  return 'ok';
}

function saveReq(overrides: Partial<Record<keyof OAuth2ClientSaveReqVO, unknown>> = {}): OAuth2ClientSaveReqVO {
  return Object.assign(new OAuth2ClientSaveReqVO(), {
    id: null,
    clientId: 'c',
    secret: 's',
    name: 'n',
    logo: 'https://a.example.com/l.png',
    description: null,
    status: 0,
    accessTokenValiditySeconds: 1800,
    refreshTokenValiditySeconds: 43200,
    redirectUris: ['https://a.example.com/cb'],
    authorizedGrantTypes: ['password'],
    scopes: null,
    autoApproveScopes: null,
    authorities: null,
    resourceIds: null,
    additionalInformation: null,
    ...overrides,
  });
}

describe('OAuth2 管理路由（对照 OAuth2ClientController、OAuth2TokenController）', () => {
  it('方法、路径与权限码', () => {
    const routes = registeredRoutes()
      .filter((route) => route.path.startsWith('/admin-api/system/oauth2-'))
      .map((route) => `${route.method} ${route.path.replace('/admin-api', '')} ${(route.access.permissions ?? []).join(',') || '-'}`)
      .sort();
    expect(routes).toEqual(
      [
        'POST /system/oauth2-client/create system:oauth2-client:create',
        'PUT /system/oauth2-client/update system:oauth2-client:update',
        'DELETE /system/oauth2-client/delete system:oauth2-client:delete',
        'DELETE /system/oauth2-client/delete-list system:oauth2-client:delete',
        'GET /system/oauth2-client/get system:oauth2-client:query',
        'GET /system/oauth2-client/page system:oauth2-client:query',
        'GET /system/oauth2-token/page system:oauth2-token:page',
        'DELETE /system/oauth2-token/delete system:oauth2-token:delete',
        'DELETE /system/oauth2-token/delete-list system:oauth2-token:delete',
      ].sort(),
    );
  });
});

describe('OAuth2ClientSaveReqVO 校验（文案取自 Java VO）', () => {
  it('各字段', () => {
    expect(message(() => validateDto(saveReq()))).toBe('ok');
    const cases: Array<[Partial<Record<keyof OAuth2ClientSaveReqVO, unknown>>, string]> = [
      [{ clientId: null }, '客户端编号不能为空'],
      [{ secret: null }, '客户端密钥不能为空'],
      [{ name: null }, '应用名不能为空'],
      [{ logo: null }, '应用图标不能为空'],
      [{ logo: 'not a url' }, '应用图标的地址不正确'],
      [{ status: null }, '状态不能为空'],
      [{ accessTokenValiditySeconds: null }, '访问令牌的有效期不能为空'],
      [{ refreshTokenValiditySeconds: null }, '刷新令牌的有效期不能为空'],
      [{ redirectUris: null }, '可重定向的 URI 地址不能为空'],
      [{ redirectUris: [''] }, '重定向的 URI 不能为空'],
      [{ redirectUris: [null] }, '重定向的 URI 不能为空'],
      [{ redirectUris: ['x'] }, '重定向的 URI 格式不正确'],
      [{ authorizedGrantTypes: null }, '授权类型不能为空'],
      [{ additionalInformation: 'abc' }, '附加信息必须是 JSON 格式'],
      [{ additionalInformation: ' {x ' }, '附加信息必须是 JSON 格式'],
      [{ additionalInformation: ' ' }, '附加信息必须是 JSON 格式'],
    ];
    for (const [overrides, expected] of cases) {
      expect(message(() => validateDto(saveReq(overrides))), JSON.stringify(overrides)).toBe(`请求参数不正确:${expected}`);
    }
    // 空列表、空 logo（@URL 放过空串）、空串附加信息与 isTypeJSON 只看首尾字符
    for (const overrides of [
      { redirectUris: [] },
      { logo: '' },
      { additionalInformation: '' },
      { additionalInformation: ' [x] ' },
      { additionalInformation: '{not json}' },
    ]) {
      expect(message(() => validateDto(saveReq(overrides))), JSON.stringify(overrides)).toBe('ok');
    }
  });
});

describe('列表列（JacksonTypeHandler）', () => {
  it('写库：null 为 NULL，null 成员写 null，按 Jackson 转义', () => {
    expect(encodeList(null)).toBeNull();
    expect(encodeList([])).toBe('[]');
    expect(encodeList(['a', null, 'b'])).toBe('["a",null,"b"]');
    expect(encodeList(['"\\/中\u0001'])).toBe('["\\"\\\\/中\\u0001"]');
  });

  it('读库：成员按 String 读取，空白与 NULL 为 null，对象成员按系统异常', () => {
    const row: OAuth2ClientRow = {
      id: 1n,
      clientId: 'c',
      secret: 's',
      name: 'n',
      logo: 'l',
      description: null,
      status: 0,
      accessTokenValiditySeconds: 1,
      refreshTokenValiditySeconds: 2,
      redirectUris: '["x"]',
      authorizedGrantTypes: ' ',
      scopes: null,
      autoApproveScopes: '[]',
      authorities: '[1,true,null,"x"]',
      resourceIds: '[1.50]',
      additionalInformation: null,
      createTime: new Date(0),
    };
    const resp = oauth2ClientResp(row);
    expect([resp.redirectUris, resp.authorizedGrantTypes, resp.scopes, resp.autoApproveScopes, resp.authorities, resp.resourceIds]).toEqual([
      ['x'],
      null,
      null,
      [],
      ['1', 'true', null, 'x'],
      ['1.50'],
    ]);
    expect(() => oauth2ClientResp({ ...row, scopes: '[{}]' })).toThrow();
    expect(() => oauth2ClientResp({ ...row, scopes: '"a"' })).toThrow();
  });
});
