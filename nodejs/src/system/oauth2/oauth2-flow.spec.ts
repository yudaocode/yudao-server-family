/**
 * 授权码、批准、授予与客户端校验的业务分支（对照 OAuth2CodeServiceImpl、OAuth2ApproveServiceImpl、OAuth2GrantServiceImpl、
 * OAuth2ClientServiceImpl#validOAuthClientFromCache）。仓储与下游服务用桩，真库链路见 test/integration/oauth2-open.it.ts。
 */
import 'reflect-metadata';

import { describe, expect, it } from 'vitest';

import { ServiceException, SystemError } from '../../framework/common/exception/service-exception.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { ClientInfo } from '../../framework/web/web-context.js';
import { OAuth2ApproveService } from './oauth2-approve.service.js';
import type { OAuth2ApproveRow, OAuth2ApproveSave } from './oauth2-approve.repository.js';
import type { OAuth2CodeInsert, OAuth2CodeRow } from './oauth2-code.repository.js';
import { OAuth2CodeService } from './oauth2-code.service.js';
import type { OAuth2ClientRow } from './oauth2-client.repository.js';
import { OAuth2GrantService } from './oauth2-grant.service.js';
import { OAuth2OpenClientService } from './oauth2-open-client.service.js';

const SCOPE = TenantScope.of(5n);

const clock = { format: (date: Date) => date.toISOString() } as unknown as ZoneClock;

/** 事务桩：直接用同一个 manager 执行；回调抛错时原样抛出。 */
const MANAGER = { tag: 'manager' };
const dataSource = {
  manager: MANAGER,
  transaction: <T>(work: (manager: unknown) => Promise<T>): Promise<T> => work(MANAGER),
};

async function failure(promise: Promise<unknown>): Promise<string> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof ServiceException) {
      return `${error.code}:${error.message}`;
    }
    if (error instanceof SystemError) {
      return `system:${error.message}`;
    }
    throw error;
  }
  return 'ok';
}

function clientRow(overrides: Partial<OAuth2ClientRow> = {}): OAuth2ClientRow {
  return {
    id: 1n,
    clientId: 'c1',
    secret: 's1',
    name: 'n',
    logo: 'l',
    description: null,
    status: 0,
    accessTokenValiditySeconds: 1800,
    refreshTokenValiditySeconds: 43_200,
    redirectUris: '["https://a.example.com/cb"]',
    authorizedGrantTypes: '["password","authorization_code"]',
    scopes: '["user.read","user.write"]',
    autoApproveScopes: '["user.read"]',
    authorities: null,
    resourceIds: null,
    additionalInformation: null,
    createTime: new Date(0),
    ...overrides,
  };
}

function clientService(row: OAuth2ClientRow | null): OAuth2OpenClientService {
  const repository = { selectByClientId: () => Promise.resolve(row) };
  return new OAuth2OpenClientService(dataSource as never, repository as never, clock);
}

describe('OAuth2OpenClientService#validOAuthClientFromCache', () => {
  it('客户端不存在、已禁用', async () => {
    expect(await failure(clientService(null).validOAuthClientFromCache('c1'))).toBe('1002020000:OAuth2 客户端不存在');
    expect(await failure(clientService(clientRow({ status: 1 })).validOAuthClientFromCache('c1'))).toBe('1002020002:OAuth2 客户端已禁用');
  });

  it('密钥：非空且不一致才报错，null、空串、undefined 不校验', async () => {
    const service = clientService(clientRow());
    expect(await failure(service.validOAuthClientFromCache('c1', 'bad'))).toBe('1002020006:无效 client_secret: {}');
    for (const secret of ['s1', '', null, undefined]) {
      expect(await failure(service.validOAuthClientFromCache('c1', secret))).toBe('ok');
    }
  });

  it('授权方式：必须在客户端的授权类型里，未传不校验', async () => {
    const service = clientService(clientRow());
    expect(await failure(service.validOAuthClientFromCache('c1', null, 'implicit'))).toBe('1002020003:不支持该授权类型');
    expect(await failure(service.validOAuthClientFromCache('c1', null, 'password'))).toBe('ok');
    expect(await failure(service.validOAuthClientFromCache('c1', null, ''))).toBe('ok');
    // 授权类型为 NULL 的客户端：任何非空类型都不支持
    expect(await failure(clientService(clientRow({ authorizedGrantTypes: null })).validOAuthClientFromCache('c1', null, 'password'))).toBe(
      '1002020003:不支持该授权类型',
    );
  });

  it('授权范围：是客户端 scopes 的子集，空集合不校验', async () => {
    const service = clientService(clientRow());
    expect(await failure(service.validOAuthClientFromCache('c1', null, null, ['user.read', 'user.write']))).toBe('ok');
    expect(await failure(service.validOAuthClientFromCache('c1', null, null, ['user.read', 'admin']))).toBe('1002020004:授权范围过大');
    expect(await failure(service.validOAuthClientFromCache('c1', null, null, []))).toBe('ok');
    expect(await failure(clientService(clientRow({ scopes: null })).validOAuthClientFromCache('c1', null, null, ['user.read']))).toBe(
      '1002020004:授权范围过大',
    );
  });

  it('回调地址：与注册的完全一致，前缀、附加路径、查询串都不通过', async () => {
    const service = clientService(clientRow());
    expect(await failure(service.validOAuthClientFromCache('c1', null, null, null, 'https://a.example.com/cb'))).toBe('ok');
    for (const uri of ['https://a.example.com/cb/x', 'https://a.example.com/cb?x=1', 'https://a.example.com', 'https://a.example.com.evil.cn/cb']) {
      expect(await failure(service.validOAuthClientFromCache('c1', null, null, null, uri))).toBe(`1002020005:无效 redirect_uri: ${uri}`);
    }
    expect(await failure(service.validOAuthClientFromCache('c1', null, null, null, ''))).toBe('ok');
  });

  it('校验顺序：密钥先于授权方式，授权方式先于范围，范围先于回调地址', async () => {
    const service = clientService(clientRow());
    expect(await failure(service.validOAuthClientFromCache('c1', 'bad', 'implicit', ['admin'], 'https://x'))).toBe('1002020006:无效 client_secret: {}');
    expect(await failure(service.validOAuthClientFromCache('c1', 's1', 'implicit', ['admin'], 'https://x'))).toBe('1002020003:不支持该授权类型');
    expect(await failure(service.validOAuthClientFromCache('c1', 's1', 'password', ['admin'], 'https://x'))).toBe('1002020004:授权范围过大');
    expect(await failure(service.validOAuthClientFromCache('c1', 's1', 'password', ['user.read'], 'https://x'))).toBe(
      '1002020005:无效 redirect_uri: https://x',
    );
  });

  it('返回值：列表列读成列表', async () => {
    const client = await clientService(clientRow()).validOAuthClientFromCache('c1');
    expect(client).toMatchObject({
      clientId: 'c1',
      redirectUris: ['https://a.example.com/cb'],
      authorizedGrantTypes: ['password', 'authorization_code'],
      scopes: ['user.read', 'user.write'],
      autoApproveScopes: ['user.read'],
    });
  });
});

describe('OAuth2CodeService', () => {
  function codeRow(overrides: Partial<OAuth2CodeRow> = {}): OAuth2CodeRow {
    return {
      id: 9n,
      code: 'c',
      userId: 1n,
      userType: 2,
      clientId: 'c1',
      scopes: '["user.read"]',
      redirectUri: 'https://a.example.com/cb',
      state: '',
      expiresTime: new Date(Date.now() + 60_000),
      ...overrides,
    };
  }

  it('创建：32 位十六进制授权码、5 分钟有效、scopes 写 JSON 数组、operator 透传', async () => {
    const inserted: Array<{ code: OAuth2CodeInsert; operator: bigint | null }> = [];
    const repository = {
      insert: (_manager: unknown, scope: unknown, code: OAuth2CodeInsert, operator: bigint | null) => {
        expect(scope).toBe(SCOPE);
        inserted.push({ code, operator });
        return Promise.resolve(1n);
      },
    };
    const service = new OAuth2CodeService(dataSource as never, repository as never);
    const before = Date.now();
    const code = await service.createAuthorizationCode(SCOPE, 7n, 7n, 2, 'c1', ['user.read', 'user.write'], 'https://a.example.com/cb', null);
    expect(code).toMatch(/^[0-9a-f]{32}$/);
    expect(inserted).toHaveLength(1);
    expect(inserted[0]?.operator).toBe(7n);
    expect(inserted[0]?.code).toMatchObject({
      code,
      userId: 7n,
      userType: 2,
      clientId: 'c1',
      scopes: '["user.read","user.write"]',
      redirectUri: 'https://a.example.com/cb',
      state: null,
    });
    const ttl = (inserted[0]?.code.expiresTime.getTime() ?? 0) - before;
    expect(ttl).toBeGreaterThanOrEqual(300_000);
    expect(ttl).toBeLessThan(301_000);

    const empty = await service.createAuthorizationCode(SCOPE, null, 7n, 2, 'c1', [], null, 's');
    expect(empty).toMatch(/^[0-9a-f]{32}$/);
    expect(inserted[1]?.code).toMatchObject({ scopes: '[]', redirectUri: null, state: 's' });
  });

  it('消费：code 为 null 或不存在、已过期（不删除）、成功时加锁读取并逻辑删除', async () => {
    const deleted: bigint[] = [];
    const locks: boolean[] = [];
    let found: OAuth2CodeRow | null = null;
    const repository = {
      selectByCode: (_manager: unknown, scope: unknown, _code: string, lock: boolean) => {
        expect(scope).toBe(SCOPE);
        locks.push(lock);
        return Promise.resolve(found);
      },
      deleteById: (_manager: unknown, scope: unknown, id: bigint) => {
        expect(scope).toBe(SCOPE);
        deleted.push(id);
        return Promise.resolve(true);
      },
    };
    const service = new OAuth2CodeService(dataSource as never, repository as never);

    expect(await failure(service.consumeAuthorizationCode(SCOPE, null, null))).toBe('1002022000:code 不存在');
    expect(locks).toEqual([]);
    expect(await failure(service.consumeAuthorizationCode(SCOPE, null, 'x'))).toBe('1002022000:code 不存在');

    found = codeRow({ expiresTime: new Date(Date.now() - 1) });
    expect(await failure(service.consumeAuthorizationCode(SCOPE, null, 'x'))).toBe('1002022001:code 已过期');
    expect(deleted).toEqual([]);

    found = codeRow();
    expect((await service.consumeAuthorizationCode(SCOPE, 5n, 'x')).id).toBe(9n);
    expect(deleted).toEqual([9n]);
    expect(locks).toEqual([true, true, true]);
  });
});

describe('OAuth2ApproveService', () => {
  interface Store {
    approves: OAuth2ApproveRow[];
    updates: OAuth2ApproveSave[];
    inserts: OAuth2ApproveSave[];
    updateResult: number;
  }

  function approveRow(scope: string, approved: boolean, expiresTime: Date): OAuth2ApproveRow {
    return { id: 1n, userId: 1n, userType: 2, clientId: 'c1', scope, approved, expiresTime };
  }

  function build(autoApproveScopes: string[] | null, approves: OAuth2ApproveRow[] = []): { service: OAuth2ApproveService; store: Store } {
    const store: Store = { approves, updates: [], inserts: [], updateResult: 0 };
    const repository = {
      selectList: (_manager: unknown, scope: unknown) => {
        expect(scope).toBe(SCOPE);
        return Promise.resolve(store.approves);
      },
      update: (_manager: unknown, scope: unknown, save: OAuth2ApproveSave) => {
        expect(scope).toBe(SCOPE);
        store.updates.push(save);
        return Promise.resolve(store.updateResult);
      },
      insert: (_manager: unknown, scope: unknown, save: OAuth2ApproveSave) => {
        expect(scope).toBe(SCOPE);
        store.inserts.push(save);
        return Promise.resolve(1n);
      },
    };
    const clients = { validOAuthClientFromCache: () => Promise.resolve({ autoApproveScopes }) };
    return { service: new OAuth2ApproveService(dataSource as never, repository as never, clients as never), store };
  }

  const future = () => new Date(Date.now() + 86_400_000);
  const past = () => new Date(Date.now() - 1000);

  it('checkForPreApproval：全部在自动授权里时逐个记为已批准（30 天），先更新、更新不到再插入', async () => {
    const { service, store } = build(['user.read', 'user.write']);
    const before = Date.now();
    expect(await service.checkForPreApproval(SCOPE, 1n, 1n, 2, 'c1', ['user.read', 'user.write'])).toBe(true);
    expect(store.updates.map((item) => [item.scope, item.approved])).toEqual([
      ['user.read', true],
      ['user.write', true],
    ]);
    expect(store.inserts).toHaveLength(2);
    const ttl = (store.inserts[0]?.expiresTime.getTime() ?? 0) - before;
    expect(ttl).toBeGreaterThanOrEqual(30 * 86_400_000);
    expect(ttl).toBeLessThan(30 * 86_400_000 + 1000);

    // 已有一行（更新到恰好 1 行）时不再插入
    const existing = build(['user.read']);
    existing.store.updateResult = 1;
    expect(await existing.service.checkForPreApproval(SCOPE, 1n, 1n, 2, 'c1', ['user.read'])).toBe(true);
    expect(existing.store.inserts).toHaveLength(0);
  });

  it('checkForPreApproval：请求为空时恒通过（hutool containsAll）；自动授权为 NULL 时看用户已批准的', async () => {
    const empty = build(null);
    expect(await empty.service.checkForPreApproval(SCOPE, 1n, 1n, 2, 'c1', [])).toBe(true);
    expect(empty.store.updates).toEqual([]);

    const approved = build(null, [approveRow('a', true, future()), approveRow('b', true, future())]);
    expect(await approved.service.checkForPreApproval(SCOPE, 1n, 1n, 2, 'c1', ['a', 'b'])).toBe(true);
    expect(approved.store.updates).toEqual([]);
  });

  it('checkForPreApproval：部分自动授权不算；用户已批准要同意且未过期', async () => {
    const partial = build(['user.read']);
    expect(await partial.service.checkForPreApproval(SCOPE, 1n, 1n, 2, 'c1', ['user.read', 'user.write'])).toBe(false);
    expect(partial.store.updates).toEqual([]);

    const mixed = build(['user.read'], [approveRow('user.write', true, future())]);
    expect(await mixed.service.checkForPreApproval(SCOPE, 1n, 1n, 2, 'c1', ['user.read', 'user.write'])).toBe(false);
    // 请求的 scope 里只要一个不在自动授权，就看用户批准：user.read 没有批准记录
    const readApproved = build(['user.read'], [approveRow('user.read', true, future()), approveRow('user.write', true, future())]);
    expect(await readApproved.service.checkForPreApproval(SCOPE, 1n, 1n, 2, 'c1', ['user.read', 'user.write'])).toBe(true);

    expect(await build(null, [approveRow('a', false, future())]).service.checkForPreApproval(SCOPE, 1n, 1n, 2, 'c1', ['a'])).toBe(false);
    expect(await build(null, [approveRow('a', true, past())]).service.checkForPreApproval(SCOPE, 1n, 1n, 2, 'c1', ['a'])).toBe(false);
  });

  it('updateAfterApproval：空请求通过；至少一个同意才通过；每项都保存；值不是布尔按系统异常', async () => {
    const { service, store } = build(null);
    expect(await service.updateAfterApproval(SCOPE, 1n, 1n, 2, 'c1', [])).toBe(true);
    expect(store.updates).toEqual([]);

    expect(
      await service.updateAfterApproval(SCOPE, 1n, 1n, 2, 'c1', [
        ['a', false],
        ['b', true],
      ]),
    ).toBe(true);
    expect(store.inserts.map((item) => [item.scope, item.approved])).toEqual([
      ['a', false],
      ['b', true],
    ]);
    expect(new Set(store.inserts.map((item) => item.expiresTime.getTime())).size).toBe(1);

    const denied = build(null);
    expect(await denied.service.updateAfterApproval(SCOPE, 1n, 1n, 2, 'c1', [['a', false]])).toBe(false);
    expect(denied.store.inserts).toHaveLength(1);

    for (const value of ['yes', 1, null]) {
      expect(await failure(build(null).service.updateAfterApproval(SCOPE, 1n, 1n, 2, 'c1', [['a', value]]))).toMatch(/^system:/);
    }
  });

  it('getApproveList：去掉已过期的，同意与拒绝的都保留', async () => {
    const { service } = build(null, [approveRow('a', true, future()), approveRow('b', false, future()), approveRow('c', true, past())]);
    expect((await service.getApproveList(SCOPE, 1n, 2, 'c1')).map((item) => item.scope)).toEqual(['a', 'b']);
  });
});

describe('OAuth2GrantService', () => {
  const clientInfo = { operator: null } as unknown as ClientInfo;
  const tenant = { id: 1n } as never;

  interface Calls {
    created: unknown[][];
    authenticated: unknown[][];
    removed: unknown[][];
  }

  function build(options: {
    code?: Partial<OAuth2CodeRow> | null;
    access?: unknown;
    refresh?: unknown;
    removed?: unknown;
  }): { service: OAuth2GrantService; calls: Calls } {
    const calls: Calls = { created: [], authenticated: [], removed: [] };
    const codeRow: OAuth2CodeRow | null =
      options.code === null || options.code === undefined
        ? null
        : {
            id: 1n,
            code: 'c',
            userId: 5n,
            userType: 2,
            clientId: 'c1',
            scopes: '["user.read"]',
            redirectUri: 'https://a.example.com/cb',
            state: 's',
            expiresTime: new Date(Date.now() + 60_000),
            ...options.code,
          };
    const tokens = {
      createAccessToken: (...args: unknown[]) => {
        calls.created.push(args);
        return Promise.resolve({ accessToken: 'at' });
      },
      refreshAccessToken: (...args: unknown[]) => {
        calls.created.push(['refresh', ...args]);
        return Promise.resolve({ accessToken: 'at' });
      },
      removeAccessToken: (...args: unknown[]) => {
        calls.removed.push(args);
        return Promise.resolve(options.removed ?? null);
      },
    };
    const repository = {
      selectAccessToken: () => Promise.resolve(options.access ?? null),
      selectRefreshToken: () => Promise.resolve(options.refresh ?? null),
    };
    const codes = { consumeAuthorizationCode: () => (codeRow === null ? Promise.reject(new Error('no code')) : Promise.resolve(codeRow)) };
    const auth = {
      authenticate: (...args: unknown[]) => {
        calls.authenticated.push(args);
        return Promise.resolve({ id: 11n });
      },
    };
    const service = new OAuth2GrantService(dataSource as never, tokens as never, repository as never, codes as never, auth as never);
    return { service, calls };
  }

  it('授权码换令牌：依次校验 client_id、redirect_uri、state；没有 state 按空串比较；scopes 来自授权码', async () => {
    const { service, calls } = build({ code: { state: '' } });
    expect(await failure(service.grantAuthorizationCodeForAccessToken(tenant, null, 'other', 'c', 'https://a.example.com/cb', null))).toBe(
      '1002021000:client_id 不匹配',
    );
    expect(await failure(service.grantAuthorizationCodeForAccessToken(tenant, null, 'c1', 'c', 'https://a.example.com/x', null))).toBe(
      '1002021001:redirect_uri 不匹配',
    );
    expect(await failure(service.grantAuthorizationCodeForAccessToken(tenant, null, 'c1', 'c', 'https://a.example.com/cb', 'x'))).toBe(
      '1002021002:state 不匹配',
    );
    expect(calls.created).toEqual([]);
    expect(await failure(service.grantAuthorizationCodeForAccessToken(tenant, 8n, 'c1', 'c', 'https://a.example.com/cb', null))).toBe('ok');
    expect(calls.created).toEqual([[tenant, 5n, 2, 'c1', 8n, ['user.read']]]);

    // 授权码没有 redirect_uri（null）时，请求带了 redirect_uri 也不匹配
    const noUri = build({ code: { redirectUri: null, state: 's' } });
    expect(await failure(noUri.service.grantAuthorizationCodeForAccessToken(tenant, null, 'c1', 'c', 'https://a.example.com/cb', 's'))).toBe(
      '1002021001:redirect_uri 不匹配',
    );
    expect(await failure(noUri.service.grantAuthorizationCodeForAccessToken(tenant, null, 'c1', 'c', null, 's'))).toBe('ok');
  });

  it('密码模式：缺省 username 按空串、password 保持 null 交给认证；签发管理员令牌', async () => {
    const { service, calls } = build({});
    await service.grantPassword(tenant, clientInfo, null, null, 'c1', ['user.read']);
    expect(calls.authenticated[0]?.slice(2)).toEqual(['', null]);
    await service.grantPassword(tenant, clientInfo, 'u', 'p', 'c1', []);
    expect(calls.authenticated[1]?.slice(2)).toEqual(['u', 'p']);
    expect(calls.created[1]).toEqual([tenant, 11n, 2, 'c1', null, []]);
  });

  it('客户端模式：用户编号 0；刷新模式缺省按空串', async () => {
    const { service, calls } = build({});
    await service.grantClientCredentials(tenant, null, 'c1', ['user.read']);
    expect(calls.created[0]).toEqual([tenant, 0n, 2, 'c1', null, ['user.read']]);
    await service.grantRefreshToken(tenant, null, null, 'c1');
    expect(calls.created[1]).toEqual(['refresh', tenant, '', 'c1', null]);
  });

  const token = (overrides: Record<string, unknown> = {}) => ({
    id: 1n,
    userId: 5n,
    userType: 2,
    userInfo: '{}',
    accessToken: 'at',
    refreshToken: 'rt',
    clientId: 'c1',
    scopes: '["user.read"]',
    expiresTime: new Date(Date.now() + 60_000),
    tenantId: 1n,
    ...overrides,
  });

  it('撤销：令牌不存在或客户端不一致为 false 且不删除；删除到返回 true，删不到（跨租户）返回 false', async () => {
    const missing = build({});
    expect(await missing.service.revokeToken(tenant, null, 'c1', 'x')).toBe(false);
    expect(missing.calls.removed).toEqual([]);

    const other = build({ access: token({ clientId: 'c2' }) });
    expect(await other.service.revokeToken(tenant, null, 'c1', 'at')).toBe(false);
    expect(other.calls.removed).toEqual([]);

    const removed = build({ access: token(), removed: token() });
    expect(await removed.service.revokeToken(tenant, 3n, 'c1', 'at')).toBe(true);
    expect(removed.calls.removed).toEqual([[tenant, 'at', 3n]]);

    const crossTenant = build({ access: token(), removed: null });
    expect(await crossTenant.service.revokeToken(tenant, null, 'c1', 'at')).toBe(false);
  });

  it('getAccessToken：按访问令牌，查不到按未过期的刷新令牌（以刷新令牌值作为 accessToken）；checkAccessToken 的 401', async () => {
    expect((await build({ access: token() }).service.getAccessToken('at'))?.accessToken).toBe('at');

    const refresh = { id: 2n, userId: 5n, userType: 2, refreshToken: 'rt', clientId: 'c1', scopes: '["a"]', expiresTime: new Date(Date.now() + 60_000), tenantId: 1n };
    expect(await build({ refresh }).service.getAccessToken('rt')).toMatchObject({ id: 2n, accessToken: 'rt', refreshToken: 'rt', clientId: 'c1', userInfo: '{}' });
    expect(await build({ refresh: { ...refresh, expiresTime: new Date(Date.now() - 1) } }).service.getAccessToken('rt')).toBeNull();
    expect(await build({}).service.getAccessToken('x')).toBeNull();

    expect(await failure(build({}).service.checkAccessToken('x'))).toBe('401:访问令牌不存在');
    expect(await failure(build({ access: token({ expiresTime: new Date(Date.now() - 1) }) }).service.checkAccessToken('at'))).toBe('401:访问令牌已过期');
    expect(await failure(build({ access: token() }).service.checkAccessToken('at'))).toBe('ok');
  });
});
