import { describe, expect, it } from 'vitest';

import { ServiceException, SystemError } from '../../common/exception/service-exception.js';
import { bindJsonObjectStream, type StreamField } from './json-stream.js';

const LOGIN: StreamField[] = [
  { name: 'username', kind: 'string' },
  { name: 'password', kind: 'string' },
];

function bind(text: string, fields: readonly StreamField[] = LOGIN): string {
  const values: Array<[string, unknown]> = [];
  try {
    bindJsonObjectStream(text, fields, (name, value) => values.push([name, value]));
  } catch (error) {
    if (error instanceof ServiceException) {
      return `${error.code}:${error.message}`;
    }
    if (error instanceof SystemError) {
      return 'system';
    }
    throw error;
  }
  return `ok ${JSON.stringify(values, (_key, value: unknown) => (typeof value === 'bigint' ? value.toString() : value))}`;
}

const MISSING = '400:请求参数类型错误: request body 缺失';
const MISMATCH = '400:请求参数类型错误';
const BLANK = '400:请求参数类型错误:';

describe('bindJsonObjectStream 根值（e2e/tests/test_json_root.py 的 Java 实跑表）', () => {
  it.each([
    ['', MISSING],
    ['\uFEFF', MISSING],
    [' \n', MISMATCH],
    ['null', MISSING],
    ['null {}', MISSING],
    ['null{}', MISSING],
    ['true', MISMATCH],
    ['true {}', MISMATCH],
    ['false]', MISMATCH],
    ['7', MISMATCH],
    ['7 {}', MISMATCH],
    ['-1.5e3\t{}', MISMATCH],
    ['"sample"', MISMATCH],
    ['"sample" {}', MISMATCH],
    ['""', BLANK],
    ['" " {}', BLANK],
    ['[]', MISMATCH],
    ['[] {}', MISMATCH],
    ['[', MISMATCH],
    ['[{}]', MISMATCH],
    ['7{}', 'system'],
    ['01 {}', 'system'],
    ['+1', 'system'],
    ['1.', 'system'],
    ['truex', 'system'],
    ['true中', 'system'],
    ['"abc', 'system'],
    ['{', 'system'],
    ['{"username":"a"', 'system'],
  ])('%j → %s', (text, expected) => {
    expect(bind(text)).toBe(expected);
  });
});

describe('bindJsonObjectStream 成员逐个绑定', () => {
  it('容器起始记号上即报类型错误，不再读后面的语法错误', () => {
    expect(bind('{"username":[]')).toBe('400:请求参数类型错误:username');
    expect(bind('{"username":[1,')).toBe('400:请求参数类型错误:username');
    expect(bind('{"username":{}}')).toBe('400:请求参数类型错误:username');
    expect(bind('{"username":"a","password":[')).toBe('400:请求参数类型错误:password');
  });

  it('首个错误按请求体里的成员顺序', () => {
    expect(bind('{"username":["user"],"password":{"value":"example"}}')).toBe('400:请求参数类型错误:username');
    expect(bind('{"password":{"value":"example"},"username":["user"]}')).toBe('400:请求参数类型错误:password');
  });

  it('重复的键逐次绑定：前一个的类型错误照报，都合法时最后一个生效', () => {
    const fields: StreamField[] = [{ name: 'status', kind: 'integer' }];
    expect(bind('{"status":"x","status":0}', fields)).toBe('400:请求参数类型错误:x');
    expect(bind('{"status":1,"status":0}', fields)).toBe('ok [["status",1],["status",0]]');
  });

  it('未知成员读完丢弃，根值之后的内容不读', () => {
    expect(bind('{"other":{"a":[1,{"b":null}]},"username":"u"} trailing')).toBe('ok [["username","u"]]');
    expect(bind('{"other":01,"username":"u"}')).toBe('system');
    expect(bind('{"username":"u"} {')).toBe('ok [["username","u"]]');
  });

  it('Jackson 2.21.4：Set<Long> 的空串报字段路径，List<String> 的空白串报空原值', () => {
    const fields: StreamField[] = [
      { name: 'postIds', kind: 'longSet' },
      { name: 'redirectUris', kind: 'stringList' },
    ];
    expect(bind('{"postIds":""}', fields)).toBe('400:请求参数类型错误:postIds');
    expect(bind('{"postIds":" "}', fields)).toBe('400:请求参数类型错误:postIds');
    expect(bind('{"redirectUris":" \\t"}', fields)).toBe(BLANK);
    expect(bind('{"redirectUris":"\\u00a0"}', fields)).toBe('400:请求参数类型错误:redirectUris');
  });

  it('集合：非数组报类型错误，成员容器带下标', () => {
    const fields: StreamField[] = [
      { name: 'ids', kind: 'longSet' },
      { name: 'uris', kind: 'stringList' },
    ];
    expect(bind('{"uris":""}', fields)).toBe(BLANK);
    expect(bind('{"uris":"a"}', fields)).toBe('400:请求参数类型错误:uris');
    expect(bind('{"uris":{}}', fields)).toBe('400:请求参数类型错误:uris');
    expect(bind('{"uris":["a",[]', fields)).toBe('400:请求参数类型错误:uris[1]');
    expect(bind('{"ids":[1,null,"2"],"uris":null}', fields)).toBe('ok [["ids",["1",null,"2"]],["uris",null]]');
  });

  it('嵌套超过 1000 层、名称超过 50000 字节按系统异常', () => {
    expect(bind(`{"other":${'['.repeat(1000)}`)).toBe('system');
    expect(bind(`{"other":${'['.repeat(998)}${']'.repeat(998)}}`)).toBe('ok []');
    expect(bind(`{"${'a'.repeat(50_001)}":1}`)).toBe('system');
  });

  it('__proto__ 成员不改原型', () => {
    expect(bind('{"other":{"__proto__":{"x":1}},"username":"u"}')).toBe('ok [["username","u"]]');
  });
});
