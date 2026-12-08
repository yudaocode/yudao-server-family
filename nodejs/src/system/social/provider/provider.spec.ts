// 社交平台 provider 的单元测试，用例取自 Go internal/system/social/provider 的 *_test.go。平台请求发到本机 http 服务
// （baseOverride），同时覆盖 nodeTransport 的 Host 头、不跟随重定向与响应体上限。
// testdata/authorize-probe.txt 原样取自 go/internal/system/social/provider/testdata：JustAuth 1.16.7 实际生成的授权地址。
import { readFileSync } from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';

import { afterEach, describe, expect, it } from 'vitest';

import { check, formEncode, getInt, getString, justAuthEncode, type LoginRequest, MAX_RESPONSE_BYTES, platformError, SocialClient } from './client.js';
import { fitColumn, type JsonObject, parseJson, rawTokenJson, rawUserInfoJson, scrubJson } from './json.js';
import type { StateStore } from './state.js';
import {
  ALL_SOCIAL_TYPES,
  AuthError,
  AuthorizeUnsupportedError,
  AuthStatus,
  type AuthToken,
  credentialsComplete,
  type Credentials,
  emptyToken,
  type Source,
  sourceOf,
} from './types.js';

/** 内存版 state 存储，语义同 RedisStateStore：值一致才删除并通过，不一致不消耗。 */
class MemStore implements StateStore {
  readonly data = new Map<string, string>();
  save(state: string, binding: string): Promise<void> {
    this.data.set(state, binding);
    return Promise.resolve();
  }
  consume(state: string, binding: string): Promise<boolean> {
    if (this.data.get(state) === binding) {
      this.data.delete(state);
      return Promise.resolve(true);
    }
    return Promise.resolve(false);
  }
}

function cred(partial: Partial<Credentials>): Credentials {
  return { clientId: '', clientSecret: '', agentId: '', publicKey: '', ...partial };
}

async function expectAuthError(promise: Promise<unknown> | (() => unknown), code: number, message: string): Promise<void> {
  let caught: unknown;
  try {
    await (typeof promise === 'function' ? promise() : promise);
  } catch (error) {
    caught = error;
  }
  expect(caught).toBeInstanceOf(AuthError);
  expect({ code: (caught as AuthError).code, message: (caught as AuthError).message }).toEqual({ code, message });
}

describe('授权地址', () => {
  const sources: Record<string, Source> = {
    GITEE: 'GITEE',
    DINGTALK: 'DINGTALK_V2',
    WECHAT_ENTERPRISE: 'WECHAT_ENTERPRISE',
    WECHAT_MP: 'WECHAT_MP',
    WECHAT_OPEN: 'WECHAT_OPEN',
    QQ: 'QQ',
    WEIBO: 'WEIBO',
  };

  // JustAuth 不编码 client_id、agentid，这里（同 Go、Rust）编码，所以含特殊字符的用例把期望里的原文替换为编码值
  it('与 JustAuth 1.16.7 探针逐字符一致', async () => {
    const lines = readFileSync(new URL('testdata/authorize-probe.txt', import.meta.url), 'utf8').split('\n').filter((line) => line !== '');
    const seen = new Map<string, number>();
    for (const line of lines) {
      const fields = line.split('|');
      expect(fields).toHaveLength(6);
      const [name = '', clientId = '', agentId = '', redirect = '', state = '', expected = ''] = fields;
      const source = sources[name];
      expect(source).toBeDefined();
      seen.set(name, (seen.get(name) ?? 0) + 1);
      const want = expected
        .replace(`client_id=${clientId}`, `client_id=${formEncode(clientId)}`)
        .replace(`appid=${clientId}`, `appid=${formEncode(clientId)}`)
        .replace(`agentid=${agentId}`, `agentid=${formEncode(agentId)}`);
      const store = new MemStore();
      const client = new SocialClient({ state: store });
      const got = await client.authorizeUrl({
        source: source as Source,
        credentials: cred({ clientId, clientSecret: 'secret', agentId }),
        redirectUri: redirect,
        state,
        binding: `1:1:${name}`,
      });
      expect(got, `${name}(${redirect})`).toBe(want);
      expect(store.data.get(state)).toBe(`1:1:${name}`);
    }
    expect(seen.size).toBe(7);
    for (const count of seen.values()) {
      expect(count).toBe(4);
    }
  });

  it('小程序、支付宝不支持，构造检查失败时不写 state', async () => {
    const store = new MemStore();
    const client = new SocialClient({ state: store });
    const all = cred({ clientId: 'id', clientSecret: 's', agentId: '1', publicKey: 'k' });
    for (const source of ['WECHAT_MINI_PROGRAM', 'ALIPAY'] as const) {
      await expect(client.authorizeUrl({ source, credentials: all, redirectUri: '', state: 'st', binding: '' })).rejects.toBeInstanceOf(
        AuthorizeUnsupportedError,
      );
    }
    await expectAuthError(
      client.authorizeUrl({ source: 'GITEE', credentials: all, redirectUri: 'ftp://x', state: 'st', binding: '' }),
      AuthStatus.ILLEGAL_REDIRECT_URI,
      'Illegal redirect uri [GITEE]',
    );
    await expectAuthError(
      client.authorizeUrl({ source: 'DINGTALK_V2', credentials: cred({ clientId: 'id' }), redirectUri: '', state: 'st', binding: '' }),
      AuthStatus.PARAMETER_INCOMPLETE,
      'Parameter incomplete [DINGTALK_V2]',
    );
    await expectAuthError(
      client.authorizeUrl({ source: 'WECHAT_ENTERPRISE', credentials: cred({ clientId: 'id', clientSecret: 's' }), redirectUri: '', state: 'st', binding: '' }),
      AuthStatus.PARAMETER_INCOMPLETE,
      'Parameter incomplete [WECHAT_ENTERPRISE]',
    );
    expect(store.data.size).toBe(0);
  });

  it('回调地址前缀', async () => {
    const c = cred({ clientId: 'id', clientSecret: 's' });
    for (const uri of ['http://x', 'https://x', 'http%3A%2F%2Fx', 'https%3A%2F%2Fx']) {
      expect(() => check('GITEE', c, uri)).not.toThrow();
    }
    for (const uri of ['', 'ftp://x', 'HTTP://x']) {
      await expectAuthError(() => check('GITEE', c, uri), AuthStatus.ILLEGAL_REDIRECT_URI, 'Illegal redirect uri [GITEE]');
    }
    for (const source of ['DINGTALK_V2', 'WECHAT_MP', 'WECHAT_MINI_PROGRAM', 'ALIPAY'] as const) {
      expect(() => check(source, c, '')).not.toThrow();
    }
  });

  it('社交平台类型与凭据完整性', () => {
    const names: Record<number, string> = {
      10: 'GITEE',
      20: 'DINGTALK_V2',
      30: 'WECHAT_ENTERPRISE',
      31: 'WECHAT_MP',
      32: 'WECHAT_OPEN',
      34: 'WECHAT_MINI_PROGRAM',
      40: 'ALIPAY',
      50: 'QQ',
      60: 'WEIBO',
    };
    expect(ALL_SOCIAL_TYPES).toHaveLength(9);
    for (const type of ALL_SOCIAL_TYPES) {
      expect(sourceOf(type)).toBe(names[type]);
    }
    expect(sourceOf(99)).toBeNull();
    expect(credentialsComplete(cred({ clientId: 'a', clientSecret: 'b' }), 'GITEE')).toBe(true);
    expect(credentialsComplete(cred({ clientId: ' ', clientSecret: 'b' }), 'GITEE')).toBe(false);
    expect(credentialsComplete(cred({ clientId: 'a', clientSecret: 'b' }), 'WECHAT_ENTERPRISE')).toBe(false);
    expect(credentialsComplete(cred({ clientId: 'a', clientSecret: 'b', agentId: '1' }), 'WECHAT_ENTERPRISE')).toBe(true);
    expect(credentialsComplete(cred({ clientId: 'a', clientSecret: 'b' }), 'ALIPAY')).toBe(false);
    expect(credentialsComplete(cred({ clientId: 'a', clientSecret: 'b', publicKey: 'k' }), 'ALIPAY')).toBe(true);
  });

  it('编码', () => {
    expect(formEncode('a b&c/中*~-._')).toBe('a+b%26c%2F%E4%B8%AD*%7E-._');
    expect(justAuthEncode('a b*~')).toBe('a%20b%2A%7E');
  });

  it('newRequest 的配置检查', async () => {
    const client = new SocialClient({ state: new MemStore() });
    await expectAuthError(() => client.newRequest(99, cred({}), null), AuthStatus.FAILURE, '社交平台未开启');
    await expectAuthError(() => client.newRequest(20, cred({ clientId: 'a' }), null), AuthStatus.FAILURE, '社交平台未配置');
    await expectAuthError(
      () => client.newRequest(40, cred({ clientId: 'a', clientSecret: 'b', publicKey: 'k' }), null),
      AuthStatus.FAILURE,
      '暂不支持支付宝小程序授权',
    );
    await expectAuthError(
      () => client.newRequest(10, cred({ clientId: 'a', clientSecret: 'b' }), null),
      AuthStatus.ILLEGAL_REDIRECT_URI,
      'Illegal redirect uri [GITEE]',
    );
    expect(client.newRequest(20, cred({ clientId: 'a', clientSecret: 'b' }), null).source).toBe('DINGTALK_V2');
  });
});

describe('脱敏', () => {
  it('原始用户数据递归删除凭据字段，不修改入参', () => {
    const value = parseJson(
      '{"accessToken":"a","refresh_token":"r","openId":"o","expireIn":7200,' +
        '"nested":[{"session_key":"s","nick":"n"}],"code":"c","corpId":"x","User_Ticket":"t","Secret":"z","mac_key":"m","idToken":"i"}',
    ) as JsonObject;
    expect(rawUserInfoJson(value)).toBe('{"corpId":"x","expireIn":7200,"nested":[{"nick":"n"}],"openId":"o"}');
    expect(value.accessToken).toBe('a');
    expect(rawUserInfoJson(undefined)).toBe('null');
    expect(rawUserInfoJson(null)).toBe('null');
  });

  it('数字保留原文，不转义 HTML 字符，U+2028 转义', () => {
    expect(rawUserInfoJson(parseJson('{"b":1.50,"a":"<x>&","big":12345678901234567890,"e":-0.0e+5}'))).toBe(
      '{"a":"<x>&","b":1.50,"big":12345678901234567890,"e":-0.0e+5}',
    );
    expect(rawUserInfoJson({ s: 'a\u2028b\u2029c' })).toBe('{"s":"a\\u2028b\\u2029c"}');
    // 键按 UTF-8 字节序（同 Go map 编码）：大写在小写前，补充平面字符在 U+FFFF 之前的字符之后
    expect(rawUserInfoJson({ b: 1, a: 2, B: 3, '\u{1F600}': 4, '\uFF01': 5 })).toBe('{"B":3,"a":2,"b":1,"！":5,"\u{1F600}":4}');
    // 不成对的代理项换成 U+FFFD（同 Go 解码）
    expect(rawUserInfoJson(parseJson('{"s":"\\ud800x"}'))).toBe('{"s":"\uFFFDx"}');
  });

  it('超过列宽存 {"truncated":true}', () => {
    expect(rawUserInfoJson({ nick: 'x'.repeat(2000) })).toBe('{"truncated":true}');
    // 恰好 1024 个字符保留：{"k":"…"} 共 8 个固定字符
    expect(rawUserInfoJson({ k: '中'.repeat(1024 - 8) })).not.toContain('truncated');
    expect(rawUserInfoJson({ k: '中'.repeat(1024 - 7) })).toBe('{"truncated":true}');
    // 按字符计（补充平面字符算 1 个）
    expect(fitColumn('\u{1F600}'.repeat(1024))).toBe('\u{1F600}'.repeat(1024));
    expect(fitColumn('ab')).toBe('ab');
  });

  it('scrubJson', () => {
    expect(scrubJson('{"accessToken":"a","unionId":"u"}')).toBe('{"unionId":"u"}');
    expect(scrubJson('null')).toBe('null');
    for (const bad of ['{"accessToken":"a",', '', '{} x']) {
      expect(scrubJson(bad)).toBeNull();
    }
  });

  it('令牌 JSON 置空凭据，字段按 Jackson 顺序', () => {
    const token: AuthToken = {
      ...emptyToken(),
      accessToken: 'a',
      refreshToken: 'r',
      idToken: 'i',
      accessCode: 'ac',
      code: 'c',
      oauthToken: 'o',
      oauthTokenSecret: 'os',
      macKey: 'mk',
      openId: 'oid',
      scope: 'sc',
      expireIn: 5,
    };
    const got = rawTokenJson(token);
    for (const leak of ['"a"', '"r"', '"i"', '"ac"', '"c"', '"o"', '"os"', '"mk"']) {
      expect(got).not.toContain(leak);
    }
    expect(got.startsWith('{"accessToken":null,"expireIn":5,"refreshToken":null,')).toBe(true);
    expect(got).toContain('"openId":"oid"');
    expect(got).toContain('"scope":"sc"');
    expect(got.endsWith('"oauthCallbackConfirmed":null,"username":null,"corpId":null}')).toBe(true);
    expect(token.accessToken).toBe('a');
    expect(rawTokenJson({ ...emptyToken(), openId: 'x'.repeat(2000) })).toBe('{"truncated":true}');
  });
});

describe('取值与错误码', () => {
  it('getString、getInt（同 fastjson 与 Go）', () => {
    const object = parseJson(
      '{"a":1,"b":"2","c":3.9,"d":null,"e":true,"f":"x","g":{"k":"<v>"},"h":99999999999,"i":" 7 ","j":"+8","k":"99999999999",' +
        '"l":-3.9,"m":1e400,"n":9223372036854775808,"o":1.5e3}',
    ) as JsonObject;
    expect(getString(object, 'a')).toBe('1');
    expect(getString(object, 'd')).toBeNull();
    expect(getString(object, 'missing')).toBeNull();
    expect(getString(object, 'e')).toBe('true');
    expect(getString(object, 'g')).toBe('{"k":"<v>"}');
    expect(getInt(object, 'b')).toBe(2);
    expect(getInt(object, 'c')).toBe(3);
    expect(getInt(object, 'missing')).toBe(0);
    expect(getInt(object, 'f')).toBe(0);
    expect(getInt(object, 'a')).toBe(1);
    // int32 截断
    expect(getInt(object, 'h')).toBe(Number(BigInt.asIntN(32, 99999999999n)));
    expect(getInt(object, 'i')).toBe(7);
    expect(getInt(object, 'j')).toBe(8);
    expect(getInt(object, 'k')).toBe(0);
    expect(getInt(object, 'l')).toBe(-3);
    expect(getInt(object, 'm')).toBe(0);
    // 超出 int64 的整数按浮点饱和到 int64 最大值，再截成 int32
    expect(getInt(object, 'n')).toBe(-1);
    expect(getInt(object, 'o')).toBe(1500);
  });

  it('platformError', () => {
    const cases: Array<[string | null, string]> = [
      ['40029', '社交平台返回错误（错误码 40029）'],
      ['Forbidden.AccessDenied_x-1', '社交平台返回错误（错误码 Forbidden.AccessDenied_x-1）'],
      ['invalid code, hint: [abc]', '社交平台返回错误'],
      ['错误', '社交平台返回错误'],
      ['a'.repeat(65), '社交平台返回错误'],
      ['', '社交平台返回错误'],
      ['a'.repeat(64), `社交平台返回错误（错误码 ${'a'.repeat(64)}）`],
      [null, '社交平台返回错误'],
    ];
    for (const [input, want] of cases) {
      expect(platformError(input)).toBe(want);
    }
  });
});

interface Recorded {
  method: string;
  path: string;
  query: URLSearchParams;
  rawQuery: string;
  host: string;
  headers: http.IncomingHttpHeaders;
  body: string;
}

type Handler = (req: Recorded, res: http.ServerResponse) => void;

const servers: http.Server[] = [];

afterEach(async () => {
  await Promise.all(servers.splice(0).map((server) => new Promise((resolve) => server.close(resolve))));
});

/** 本机平台替身：记录每次请求的 Host、路径与请求体。 */
async function fake(handler: Handler): Promise<{ base: string; calls: Recorded[]; server: http.Server }> {
  const calls: Recorded[] = [];
  const server = http.createServer((req, res) => {
    const chunks: Buffer[] = [];
    req.on('data', (chunk: Buffer) => chunks.push(chunk));
    req.on('end', () => {
      const url = new URL(req.url ?? '/', 'http://placeholder');
      const recorded: Recorded = {
        method: req.method ?? '',
        path: url.pathname,
        query: url.searchParams,
        rawQuery: url.search.slice(1),
        host: req.headers.host ?? '',
        headers: req.headers,
        body: Buffer.concat(chunks).toString('utf8'),
      };
      calls.push(recorded);
      handler(recorded, res);
    });
  });
  servers.push(server);
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address() as AddressInfo;
  return { base: `http://127.0.0.1:${port}/`, calls, server };
}

function writeJson(res: http.ServerResponse, body: string, status = 200): void {
  res.writeHead(status, { 'Content-Type': 'application/json' });
  res.end(body);
}

const BINDING = '1:2:20:7';

function storeWith(...states: string[]): MemStore {
  const store = new MemStore();
  for (const state of states) {
    store.data.set(state, BINDING);
  }
  return store;
}

function loginReq(source: Source, credentials: Credentials, code: string, state: string): LoginRequest {
  return { source, credentials, redirectUri: '', code, state, binding: BINDING };
}

describe('授权码登录', () => {
  it('钉钉：换码与取用户，Host 头保留平台域名', async () => {
    const f = await fake((req, res) => {
      if (req.path === '/v1.0/oauth2/userAccessToken') {
        expect(req.method).toBe('POST');
        expect(req.headers['content-type']).toBe('application/json');
        expect(req.body).toBe('{"clientId":"cid","clientSecret":"sec","code":"the-code","grantType":"authorization_code"}');
        writeJson(res, '{"accessToken":"AT","refreshToken":"RT","expireIn":7200,"corpId":"corp"}');
      } else if (req.path === '/v1.0/contact/users/me') {
        expect(req.headers['x-acs-dingtalk-access-token']).toBe('AT');
        writeJson(res, '{"openId":"oid","unionId":"uid","nick":"昵称","avatarUrl":"http://a/b.png","mobile":"1","code":"x"}');
      } else {
        res.writeHead(404).end();
      }
    });
    const client = new SocialClient({ state: storeWith('st'), baseOverride: f.base });
    const user = await client.login(loginReq('DINGTALK_V2', cred({ clientId: 'cid', clientSecret: 'sec' }), 'the-code', 'st'));
    expect([user.uuid, user.nickname, user.avatar]).toEqual(['uid', '昵称', 'http://a/b.png']);
    expect(f.calls.map((call) => call.host)).toEqual(['api.dingtalk.com', 'api.dingtalk.com']);
    expect(rawTokenJson(user.token)).toBe(
      '{"accessToken":null,"expireIn":7200,"refreshToken":null,"refreshTokenExpireIn":0,"uid":null,"openId":"oid","accessCode":null,' +
        '"unionId":"uid","scope":null,"tokenType":null,"idToken":null,"macAlgorithm":null,"macKey":null,"code":null,"snapshotUser":false,' +
        '"oauthToken":null,"oauthTokenSecret":null,"userId":null,"screenName":null,"oauthCallbackConfirmed":null,"username":null,"corpId":"corp"}',
    );
    expect(user.token.accessToken).toBe('AT');
    expect(rawUserInfoJson(user.rawUserInfo)).toBe('{"avatarUrl":"http://a/b.png","mobile":"1","nick":"昵称","openId":"oid","unionId":"uid"}');
  });

  it('钉钉：平台错误不带原文，没有 unionId 时 uuid 为空', async () => {
    const c = cred({ clientId: 'cid', clientSecret: 'sec' });
    let f = await fake((_req, res) => writeJson(res, '{"code":"InvalidAuthenticationCode","message":"secret detail 1.2.3.4","requestid":"r"}'));
    await expectAuthError(
      new SocialClient({ state: storeWith('st'), baseOverride: f.base }).login(loginReq('DINGTALK_V2', c, 'c', 'st')),
      AuthStatus.FAILURE,
      '社交平台返回错误（错误码 InvalidAuthenticationCode） [DINGTALK_V2]',
    );
    f = await fake((_req, res) => writeJson(res, '{"code":"bad code, hint: [x]"}'));
    await expectAuthError(
      new SocialClient({ state: storeWith('st'), baseOverride: f.base }).login(loginReq('DINGTALK_V2', c, 'c', 'st')),
      AuthStatus.FAILURE,
      '社交平台返回错误 [DINGTALK_V2]',
    );
    f = await fake((req, res) => writeJson(res, req.path === '/v1.0/oauth2/userAccessToken' ? '{"accessToken":"AT"}' : '{"nick":"n"}'));
    const user = await new SocialClient({ state: storeWith('st'), baseOverride: f.base }).login(loginReq('DINGTALK_V2', c, 'c', 'st'));
    expect(user.uuid).toBe('');
  });

  for (const withTicket of [false, true]) {
    it(`企业微信（user_ticket=${withTicket}）`, async () => {
      const f = await fake((req, res) => {
        switch (req.path) {
          case '/cgi-bin/gettoken':
            expect(req.query.get('corpid')).toBe('ww id');
            expect(req.query.get('corpsecret')).toBe('sec&1');
            expect(req.rawQuery).toContain('corpid=ww+id&corpsecret=sec%261');
            writeJson(res, '{"errcode":0,"errmsg":"ok","access_token":"AT","expires_in":7200}');
            break;
          case '/cgi-bin/user/getuserinfo':
            expect([req.query.get('access_token'), req.query.get('code')]).toEqual(['AT', 'c&d']);
            writeJson(res, withTicket ? '{"errcode":0,"UserId":"zhang","user_ticket":"TICKET"}' : '{"errcode":0,"UserId":"zhang"}');
            break;
          case '/cgi-bin/user/get':
            expect([req.query.get('access_token'), req.query.get('userid')]).toEqual(['AT', 'zhang']);
            writeJson(res, '{"errcode":0,"userid":"zhang","alias":"张","avatar":"http://a/1"}');
            break;
          case '/cgi-bin/auth/getuserdetail':
            expect(req.query.get('access_token')).toBe('AT');
            expect(req.body).toBe('{"user_ticket":"TICKET"}');
            writeJson(res, '{"errcode":0,"mobile":"13800000000","avatar":"http://a/2"}');
            break;
          default:
            res.writeHead(404).end();
        }
      });
      const client = new SocialClient({ state: storeWith('st'), baseOverride: f.base });
      const user = await client.login(loginReq('WECHAT_ENTERPRISE', cred({ clientId: 'ww id', clientSecret: 'sec&1', agentId: '1000' }), 'c&d', 'st'));
      expect([user.uuid, user.nickname, user.token.code, user.token.expireIn]).toEqual(['zhang', '张', 'c&d', 7200]);
      expect(new Set(f.calls.map((call) => call.host))).toEqual(new Set(['qyapi.weixin.qq.com']));
      expect(f.calls.some((call) => call.path === '/cgi-bin/auth/getuserdetail')).toBe(withTicket);
      // 敏感信息覆盖同名键；头像在合并之后取，与原始数据一致
      const wantAvatar = withTicket ? 'http://a/2' : 'http://a/1';
      expect(user.avatar).toBe(wantAvatar);
      expect((user.rawUserInfo as JsonObject).avatar).toBe(wantAvatar);
    });
  }

  it('企业微信：错误码与没有 UserId', async () => {
    const c = cred({ clientId: 'ww', clientSecret: 'sec', agentId: '1' });
    let f = await fake((_req, res) => writeJson(res, '{"errcode":40001,"errmsg":"invalid credential, hint: [abc], from ip: 1.2.3.4"}'));
    await expectAuthError(
      new SocialClient({ state: storeWith('st'), baseOverride: f.base }).login(loginReq('WECHAT_ENTERPRISE', c, 'c', 'st')),
      AuthStatus.FAILURE,
      '社交平台返回错误（错误码 40001） [WECHAT_ENTERPRISE]',
    );
    f = await fake((req, res) =>
      writeJson(res, req.path === '/cgi-bin/gettoken' ? '{"errcode":0,"access_token":"AT"}' : '{"errcode":0,"OpenId":"o","DeviceId":"d"}'),
    );
    await expectAuthError(
      new SocialClient({ state: storeWith('st'), baseOverride: f.base }).login(loginReq('WECHAT_ENTERPRISE', c, 'c', 'st')),
      AuthStatus.UNIDENTIFIED_PLATFORM,
      'Unidentified platform [WECHAT_ENTERPRISE]',
    );
    expect(f.calls.some((call) => call.path === '/cgi-bin/user/get')).toBe(false);
  });

  it('微信公众号', async () => {
    const f = await fake((req, res) => {
      if (req.path === '/sns/oauth2/access_token') {
        expect(Object.fromEntries(req.query)).toEqual({ appid: 'wx1', secret: 'sec', code: 'c', grant_type: 'authorization_code' });
        writeJson(res, '{"access_token":"AT","expires_in":7200,"refresh_token":"RT","openid":"OID","scope":"snsapi_userinfo","is_snapshotuser":1}');
      } else {
        expect(Object.fromEntries(req.query)).toEqual({ access_token: 'AT', openid: 'OID', lang: 'zh_CN' });
        writeJson(res, '{"openid":"OID","nickname":"昵","headimgurl":"http://h","unionid":"UNION"}');
      }
    });
    const user = await new SocialClient({ state: storeWith('st'), baseOverride: f.base }).login(
      loginReq('WECHAT_MP', cred({ clientId: 'wx1', clientSecret: 'sec' }), 'c', 'st'),
    );
    expect([user.uuid, user.nickname, user.avatar, user.token.unionId, user.token.snapshotUser]).toEqual(['OID', '昵', 'http://h', 'UNION', true]);
    expect(new Set(f.calls.map((call) => call.host))).toEqual(new Set(['api.weixin.qq.com']));
  });

  it('微信公众号 snsapi_base 不取用户信息', async () => {
    const f = await fake((_req, res) =>
      writeJson(res, '{"access_token":"AT","expires_in":7200,"refresh_token":"RT","openid":"OID","scope":"snsapi_base"}'),
    );
    const user = await new SocialClient({ state: storeWith('st'), baseOverride: f.base }).login(
      loginReq('WECHAT_MP', cred({ clientId: 'wx1', clientSecret: 'sec' }), 'c', 'st'),
    );
    expect(f.calls.map((call) => call.path)).toEqual(['/sns/oauth2/access_token']);
    expect([user.uuid, user.nickname, user.avatar]).toEqual(['OID', null, null]);
    const raw = user.rawUserInfo as JsonObject;
    expect('uid' in raw).toBe(false);
    expect(raw.accessToken).toBe('AT');
    expect(rawUserInfoJson(user.rawUserInfo)).toBe('{"expireIn":7200,"openId":"OID","refreshTokenExpireIn":0,"scope":"snsapi_base","snapshotUser":false}');
  });

  it('微信公众号：有 errcode 就失败（包括 0）', async () => {
    for (const [body, code] of [
      ['{"errcode":40029,"errmsg":"invalid code, rid: 6123"}', 40029],
      ['{"errcode":0,"errmsg":"ok"}', 0],
    ] as const) {
      const f = await fake((_req, res) => writeJson(res, body));
      await expectAuthError(
        new SocialClient({ state: storeWith('st'), baseOverride: f.base }).login(loginReq('WECHAT_MP', cred({ clientId: 'wx1', clientSecret: 'sec' }), 'c', 'st')),
        code,
        `社交平台返回错误（错误码 ${code}）`,
      );
    }
  });

  it('微信小程序忽略 state', async () => {
    const f = await fake((req, res) => {
      expect(req.path).toBe('/sns/jscode2session');
      expect(Object.fromEntries(req.query)).toEqual({ appid: 'wxm', secret: 'sec', js_code: 'c', grant_type: 'authorization_code' });
      writeJson(res, '{"openid":"OID","session_key":"SK","unionid":"UN"}');
    });
    const store = new MemStore();
    const user = await new SocialClient({ state: store, baseOverride: f.base }).login(
      loginReq('WECHAT_MINI_PROGRAM', cred({ clientId: 'wxm', clientSecret: 'sec' }), 'c', ''),
    );
    expect([user.uuid, user.nickname, user.avatar, user.rawUserInfo]).toEqual(['OID', '', '', undefined]);
    expect([user.token.accessToken, user.token.unionId]).toEqual(['SK', 'UN']);
    const tokenJson = rawTokenJson(user.token);
    expect(tokenJson).not.toContain('SK');
    expect(tokenJson).toContain('"accessToken":null');
    expect(tokenJson).toContain('"openId":"OID"');
    expect(rawUserInfoJson(user.rawUserInfo)).toBe('null');

    const f2 = await fake((_req, res) => writeJson(res, '{"errcode":40029,"errmsg":"invalid code"}'));
    await expectAuthError(
      new SocialClient({ state: store, baseOverride: f2.base }).login(loginReq('WECHAT_MINI_PROGRAM', cred({ clientId: 'wxm', clientSecret: 'sec' }), 'c', '')),
      40029,
      '社交平台返回错误（错误码 40029）',
    );
  });

  it('登录前检查：code、state（上下文不符不消耗，超长不查缓存）、回调地址与凭据', async () => {
    // 不应请求平台：末尾检查没有任何请求
    const f = await fake((_req, res) => res.writeHead(500).end());
    const c = cred({ clientId: 'cid', clientSecret: 'sec' });
    const store = storeWith('st');
    const client = new SocialClient({ state: store, baseOverride: f.base });
    await expectAuthError(client.login(loginReq('DINGTALK_V2', c, '', 'st')), AuthStatus.ILLEGAL_CODE, 'Illegal code [DINGTALK_V2]');
    await expectAuthError(client.login(loginReq('DINGTALK_V2', c, 'c', '')), AuthStatus.ILLEGAL_STATE, 'Illegal state [DINGTALK_V2]');
    await expectAuthError(client.login(loginReq('DINGTALK_V2', c, 'c', 'other')), AuthStatus.ILLEGAL_STATE, 'Illegal state [DINGTALK_V2]');
    await expectAuthError(
      client.login({ ...loginReq('DINGTALK_V2', c, 'c', 'st'), binding: '9:2:20:7' }),
      AuthStatus.ILLEGAL_STATE,
      'Illegal state [DINGTALK_V2]',
    );
    expect(store.data.has('st')).toBe(true);
    const long = 's'.repeat(129);
    const edge = 's'.repeat(128);
    store.data.set(long, BINDING);
    store.data.set(edge, BINDING);
    await expectAuthError(client.login(loginReq('DINGTALK_V2', c, 'c', long)), AuthStatus.ILLEGAL_STATE, 'Illegal state [DINGTALK_V2]');
    expect(store.data.has(long)).toBe(true);
    await expectAuthError(
      client.login({ ...loginReq('GITEE', c, 'c', edge), redirectUri: 'https://x/cb' }),
      AuthStatus.FAILURE,
      '暂不支持该平台的授权码登录 [GITEE]',
    );
    expect(store.data.has(edge)).toBe(false);
    store.data.delete(long);
    for (const source of ['GITEE', 'WECHAT_OPEN', 'QQ', 'WEIBO'] as const) {
      await expectAuthError(client.login(loginReq(source, c, 'c', 'st')), AuthStatus.ILLEGAL_REDIRECT_URI, `Illegal redirect uri [${source}]`);
    }
    await expectAuthError(
      client.login(loginReq('DINGTALK_V2', cred({ clientId: 'x' }), 'c', 'st')),
      AuthStatus.PARAMETER_INCOMPLETE,
      'Parameter incomplete [DINGTALK_V2]',
    );
    await expectAuthError(client.login(loginReq('ALIPAY', c, 'c', '')), AuthStatus.FAILURE, '暂不支持该平台的授权码登录 [ALIPAY]');
    await expectAuthError(
      client.login({ ...loginReq('GITEE', c, 'c', 'st'), redirectUri: 'https://x/cb' }),
      AuthStatus.FAILURE,
      '暂不支持该平台的授权码登录 [GITEE]',
    );
    expect(store.data.has('st')).toBe(false);
    await expectAuthError(client.login(loginReq('DINGTALK_V2', c, 'c', 'st')), AuthStatus.ILLEGAL_STATE, 'Illegal state [DINGTALK_V2]');
    expect(f.calls).toHaveLength(0);
  });
});

describe('平台请求', () => {
  const c = cred({ clientId: 'ww', clientSecret: 'TOPSECRET', agentId: '1' });

  it('网络错误与非 JSON 响应只给本地文案', async () => {
    const f = await fake(() => undefined);
    const client = new SocialClient({ state: storeWith('st'), baseOverride: f.base });
    await new Promise((resolve) => f.server.close(resolve));
    await expectAuthError(
      client.login(loginReq('WECHAT_ENTERPRISE', c, 'CODE123', 'st')),
      AuthStatus.FAILURE,
      '请求社交平台失败 [WECHAT_ENTERPRISE]',
    );
    for (const body of ['<html>nope TOPSECRET</html>', '[1]', '"x"', '', '{"a":1} x']) {
      const g = await fake((_req, res) => res.end(body));
      await expectAuthError(
        new SocialClient({ state: storeWith('st'), baseOverride: g.base }).login(loginReq('WECHAT_ENTERPRISE', c, 'c', 'st')),
        AuthStatus.FAILURE,
        '社交平台响应不是合法的 JSON [WECHAT_ENTERPRISE]',
      );
    }
  });

  it('不跟随重定向', async () => {
    const target = await fake((_req, res) => writeJson(res, '{"errcode":0}'));
    const f = await fake((_req, res) => {
      res.writeHead(302, { Location: `${target.base}evil` }).end();
    });
    await expectAuthError(
      new SocialClient({ state: storeWith('st'), baseOverride: f.base }).login(loginReq('WECHAT_ENTERPRISE', c, 'c', 'st')),
      AuthStatus.FAILURE,
      '社交平台响应不是合法的 JSON [WECHAT_ENTERPRISE]',
    );
    expect(target.calls).toHaveLength(0);
  });

  it('不看状态码；响应体超过 8 MiB 为「社交平台响应过大」', async () => {
    const f = await fake((_req, res) => writeJson(res, '{"errcode":40029,"errmsg":"invalid code, hint: [x] from ip: 1.2.3.4"}', 500));
    await expectAuthError(
      new SocialClient({ state: storeWith('st'), baseOverride: f.base }).login(loginReq('WECHAT_ENTERPRISE', c, 'c', 'st')),
      AuthStatus.FAILURE,
      '社交平台返回错误（错误码 40029） [WECHAT_ENTERPRISE]',
    );
    const big = await fake((_req, res) => res.end(`{"errcode":0,"pad":"${'x'.repeat(MAX_RESPONSE_BYTES)}"}`));
    await expectAuthError(
      new SocialClient({ state: storeWith('st'), baseOverride: big.base }).login(loginReq('WECHAT_ENTERPRISE', c, 'c', 'st')),
      AuthStatus.FAILURE,
      '社交平台响应过大 [WECHAT_ENTERPRISE]',
    );
  });
});
