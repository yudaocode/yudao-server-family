import { describe, expect, it } from 'vitest';

import {
  appendUri,
  buildAuthorizationCodeRedirectUri,
  buildImplicitRedirectUri,
  buildScopes,
  buildScopeStr,
  buildUnsuccessfulRedirect,
  collContains,
  containsAll,
  getExpiresIn,
  javaToString,
  obtainBasicAuthorization,
  parseJsonMap,
  parseScopes,
} from './oauth2-utils.js';

const basicHeader = (text: string): string => `Basic ${Buffer.from(text, 'utf8').toString('base64')}`;
const noParams = (): string | null => null;

describe('scope 的拆分与拼接（OAuth2Utils）', () => {
  it('buildScopes 按单个空格切开，不去空项（hutool StrUtil.split）', () => {
    expect(buildScopes(null)).toEqual([]);
    expect(buildScopes('')).toEqual(['']);
    expect(buildScopes('user.read')).toEqual(['user.read']);
    expect(buildScopes('a b')).toEqual(['a', 'b']);
    expect(buildScopes('a  b ')).toEqual(['a', '', 'b', '']);
  });

  it('buildScopeStr 用空格连接，null 得到 null', () => {
    expect(buildScopeStr(null)).toBeNull();
    expect(buildScopeStr([])).toBe('');
    expect(buildScopeStr(['a', 'b'])).toBe('a b');
  });

  it('parseScopes 读 JSON 数组，NULL 与空白为 null', () => {
    expect(parseScopes(null)).toBeNull();
    expect(parseScopes('')).toBeNull();
    expect(parseScopes('[]')).toEqual([]);
    expect(parseScopes('["user.read","user.write"]')).toEqual(['user.read', 'user.write']);
  });

  it('getExpiresIn 向零取整', () => {
    const now = new Date('2026-01-01T00:00:00.000Z');
    expect(getExpiresIn(new Date(now.getTime() + 1_800_900), now)).toBe(1800n);
    expect(getExpiresIn(new Date(now.getTime() - 1_500), now)).toBe(-1n);
    expect(getExpiresIn(new Date(now.getTime() - 500), now)).toBe(0n);
  });
});

describe('hutool CollUtil.containsAll / contains', () => {
  it('集合 1 为空时看集合 2 是否为空，集合 2 为空时为 true，否则是子集', () => {
    expect(containsAll(null, null)).toBe(true);
    expect(containsAll([], [])).toBe(true);
    expect(containsAll(null, ['a'])).toBe(false);
    expect(containsAll(['a'], [])).toBe(true);
    expect(containsAll(['a', 'b'], ['b'])).toBe(true);
    expect(containsAll(['a', 'b'], ['b', 'b'])).toBe(true);
    expect(containsAll(['a'], ['a', 'c'])).toBe(false);
  });

  it('contains 在集合为空时为 false', () => {
    expect(collContains(null, 'a')).toBe(false);
    expect(collContains([], 'a')).toBe(false);
    expect(collContains(['a', null], 'a')).toBe(true);
    expect(collContains(['a'], 'a/')).toBe(false);
  });
});

describe('HttpUtils#obtainBasicAuthorization', () => {
  it('Authorization 头的 Basic：第一个冒号前后分开', () => {
    expect(obtainBasicAuthorization(basicHeader('tudou:secret'), noParams)).toEqual(['tudou', 'secret']);
    expect(obtainBasicAuthorization(basicHeader('c:s:t'), noParams)).toEqual(['c', 's:t']);
    expect(obtainBasicAuthorization(basicHeader('用户:密钥'), noParams)).toEqual(['用户', '密钥']);
  });

  it('没有冒号、冒号后为空、client_id 为空时不通过', () => {
    expect(obtainBasicAuthorization(basicHeader('onlyid'), noParams)).toBeNull();
    expect(obtainBasicAuthorization(basicHeader('id:'), noParams)).toBeNull();
    expect(obtainBasicAuthorization(basicHeader(':secret'), noParams)).toBeNull();
  });

  it('头不是 Basic 或没有可见字符时取 client_id、client_secret 参数', () => {
    const params: Record<string, string> = { client_id: 'p-id', client_secret: 'p-secret' };
    const read = (name: string): string | null => params[name] ?? null;
    expect(obtainBasicAuthorization(null, read)).toEqual(['p-id', 'p-secret']);
    expect(obtainBasicAuthorization('Bearer abc', read)).toEqual(['p-id', 'p-secret']);
    expect(obtainBasicAuthorization('Basic   ', read)).toEqual(['p-id', 'p-secret']);
    expect(obtainBasicAuthorization('Bearer abc', (name) => (name === 'client_id' ? 'only' : null))).toBeNull();
    expect(obtainBasicAuthorization(null, noParams)).toBeNull();
  });

  it('头里有 Basic 时不再看参数，Basic 区分大小写', () => {
    const read = (): string => 'x';
    expect(obtainBasicAuthorization(basicHeader('a:'), read)).toBeNull();
    expect(obtainBasicAuthorization(`basic ${Buffer.from('a:b').toString('base64')}`, read)).toEqual(['x', 'x']);
  });
});

describe('HttpUtils#append（授权码模式，写在查询串）', () => {
  it('追加 code、state', () => {
    expect(buildAuthorizationCodeRedirectUri('https://www.iocoder.cn/callback', 'abc', 'xyz')).toBe(
      'https://www.iocoder.cn/callback?code=abc&state=xyz',
    );
    expect(buildAuthorizationCodeRedirectUri('https://www.iocoder.cn', 'abc', null)).toBe('https://www.iocoder.cn?code=abc');
  });

  it('state 为空串照样写出', () => {
    expect(buildAuthorizationCodeRedirectUri('https://a.cn/cb', 'c', '')).toBe('https://a.cn/cb?code=c&state=');
  });

  it('保留已有查询参数与端口，同名参数按名字分组', () => {
    expect(buildAuthorizationCodeRedirectUri('http://127.0.0.1:48080/cb?x=1', 'c', null)).toBe('http://127.0.0.1:48080/cb?x=1&code=c');
    expect(buildAuthorizationCodeRedirectUri('https://a.cn/cb?a=1&b=2&a=3', 'c', null)).toBe('https://a.cn/cb?a=1&a=3&b=2&code=c');
    expect(buildAuthorizationCodeRedirectUri('https://a.cn/cb?flag', 'c', null)).toBe('https://a.cn/cb?flag&code=c');
  });

  it('参数值按 QUERY_PARAM 规则编码：空格、&、=、% 编码，+ 与 / 不编码', () => {
    expect(buildAuthorizationCodeRedirectUri('https://a.cn/cb', 'c', 'a b&c=d+e/f%g中')).toBe(
      'https://a.cn/cb?code=c&state=a%20b%26c%3Dd+e/f%25g%E4%B8%AD',
    );
  });

  it('已有的 fragment 保留在最后', () => {
    expect(buildAuthorizationCodeRedirectUri('https://a.cn/cb#top', 'c', null)).toBe('https://a.cn/cb?code=c#top');
  });

  it('base 含空格、孤立的 % 时按 java.net.URI 的规则引用，非 ASCII 字符保留', () => {
    expect(buildAuthorizationCodeRedirectUri('https://a.cn/a b', 'c', null)).toBe('https://a.cn/a%20b?code=c');
    expect(buildAuthorizationCodeRedirectUri('https://a.cn/100%', 'c', null)).toBe('https://a.cn/100%25?code=c');
    expect(buildAuthorizationCodeRedirectUri('https://a.cn/路径', 'c', null)).toBe('https://a.cn/路径?code=c');
    // 已经是合法编码的地址原样保留，不重复编码
    expect(buildAuthorizationCodeRedirectUri('https://a.cn/a%20b', 'c', null)).toBe('https://a.cn/a%20b?code=c');
  });

  it('自定义协议的层级地址', () => {
    expect(buildAuthorizationCodeRedirectUri('myapp://callback', 'c', null)).toBe('myapp://callback?code=c');
  });

  it('不透明地址与没有主机的 http 地址按系统异常', () => {
    expect(() => buildAuthorizationCodeRedirectUri('mailto:a@b.cn', 'c', null)).toThrow();
    expect(() => buildAuthorizationCodeRedirectUri('https:///x', 'c', null)).toThrow();
  });

  it('appendUri 直接使用：键映射到实际参数名', () => {
    expect(appendUri('https://a.cn', [['extra_foo', 'bar']], new Map([['extra_foo', 'foo']]), false)).toBe('https://a.cn?foo=bar');
  });
});

describe('HttpUtils#append（简化模式，写在 fragment）', () => {
  it('依次是 access_token、token_type、state、expires_in、scope', () => {
    const expires = new Date(Date.now() + 1_800_500);
    const uri = buildImplicitRedirectUri('https://a.cn/cb', 'tk', 's1', expires, ['user.read', 'user.write'], null);
    expect(uri).toMatch(/^https:\/\/a\.cn\/cb#access_token=tk&token_type=bearer&state=s1&expires_in=(1800|1799)&scope=user\.read%20user\.write$/);
  });

  it('没有 state、没有 scope 时不写；fragment 里 & 与 = 不编码', () => {
    const uri = buildImplicitRedirectUri('https://a.cn/cb', 'tk', 'a&b=c', null, [], null);
    expect(uri).toBe('https://a.cn/cb#access_token=tk&token_type=bearer&state=a&b=c');
  });

  it('base 原有的 fragment 排在最前（已解码再编码），替换原 fragment', () => {
    const uri = buildImplicitRedirectUri('https://a.cn/cb#/login%20x', 'tk', null, null, [], null);
    expect(uri).toBe('https://a.cn/cb#/login%20x&access_token=tk&token_type=bearer');
  });

  it('附加信息：非 null 成员写成 成员名=值，Java 的 toString 写法', () => {
    const uri = buildImplicitRedirectUri('https://a.cn/cb', 'tk', null, null, [], {
      foo: 'bar baz',
      n: 1,
      skip: null,
      flag: true,
      list: [1, 'x'],
    });
    expect(uri).toBe('https://a.cn/cb#access_token=tk&token_type=bearer&foo=bar%20baz&n=1&flag=true&list=%5B1,%20x%5D');
  });

  it('授权被拒：code 模式写在查询串，token 模式写在 fragment', () => {
    expect(buildUnsuccessfulRedirect('https://a.cn/cb', 'code', '1', 'access_denied', 'User denied access')).toBe(
      'https://a.cn/cb?error=access_denied&error_description=User%20denied%20access&state=1',
    );
    expect(buildUnsuccessfulRedirect('https://a.cn/cb', 'token', null, 'access_denied', 'User denied access')).toBe(
      'https://a.cn/cb#error=access_denied&error_description=User%20denied%20access',
    );
  });
});

describe('JsonUtils.parseObject(text, Map.class) 与 Java toString', () => {
  it('空串与 null 为 null，对象按成员读出', () => {
    expect(parseJsonMap(null)).toBeNull();
    expect(parseJsonMap('')).toBeNull();
    expect(parseJsonMap('null')).toBeNull();
    expect(parseJsonMap('{"a":true,"b":false}')).toEqual({ a: true, b: false });
  });

  it('不是 JSON 对象时按系统异常', () => {
    expect(() => parseJsonMap('abc')).toThrow();
    expect(() => parseJsonMap('[1]')).toThrow();
    expect(() => parseJsonMap('12')).toThrow();
  });

  it('浮点数按 Java Double 写出 .0', () => {
    expect(javaToString(parseJsonMap('{"x":1.0}')?.x)).toBe('1.0');
    expect(javaToString(parseJsonMap('{"x":1.5}')?.x)).toBe('1.5');
    expect(javaToString(parseJsonMap('{"x":2}')?.x)).toBe('2');
  });

  it('javaToString：列表与对象', () => {
    expect(javaToString(['a', 2, null])).toBe('[a, 2, null]');
    expect(javaToString({ k: 'v', n: { z: 1 } })).toBe('{k=v, n={z=1}}');
  });
});
