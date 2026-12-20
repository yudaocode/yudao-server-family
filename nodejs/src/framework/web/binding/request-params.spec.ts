import { describe, expect, it } from 'vitest';

import { ServiceException, SystemError } from '../../common/exception/service-exception.js';
import {
  optionalBool,
  optionalLong,
  type ParamSource,
  parseLocalDateTime,
  QueryBinder,
  requiredLong,
  requiredLongList,
  requiredStringList,
} from './request-params.js';

/** 与 Servlet 一样按 `&` 拆分、`+` 为空格；`name` 不存在时回退 `name[]`。 */
function source(query: string): ParamSource {
  const params = new URLSearchParams(query);
  return {
    raw: (name) => params.getAll(name),
    all: (name) => {
      const values = params.getAll(name);
      return values.length > 0 ? values : params.getAll(`${name}[]`);
    },
    names: () => [...params.keys()],
  };
}

function messageOf(action: () => unknown): string {
  try {
    action();
  } catch (error) {
    if (error instanceof ServiceException) {
      return `${error.code}:${error.message}`;
    }
    throw error;
  }
  return 'ok';
}

describe('@RequestParam 类型转换', () => {
  // 期望文案同 Go params_test.go（Spring 6.2.19 RequestParamMethodArgumentResolver 实跑）
  const prefix = "400:请求参数类型错误:Method parameter ";
  const cases: Array<[string, (s: ParamSource) => unknown, string]> = [
    ['id=abc', (s) => requiredLong(s, 'id'), `'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: "abc"`],
    ['id=+1+2x+', (s) => requiredLong(s, 'id'), `'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: "12x"`],
    ['id=0x1g', (s) => requiredLong(s, 'id'), `'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: "1g" under radix 16`],
    ['id=-0x', (s) => requiredLong(s, 'id'), `'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: "-" under radix 16`],
    ['id=0x-1', (s) => requiredLong(s, 'id'), `'id': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; Sign character in wrong position`],
    ['id=x+y&id=1', (s) => requiredLong(s, 'id'), `'id': Failed to convert value of type 'java.lang.String[]' to required type 'java.lang.Long'; For input string: "xy,1"`],
    ['ids=1,x+y,2', (s) => requiredLongList(s, 'ids'), `'ids': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; For input string: "1,xy,2"`],
    ['ids=+0x1,+0x-2', (s) => requiredLongList(s, 'ids'), `'ids': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; For input string: "1,0x-2" under radix 16`],
    ['ids=1&ids=x+y', (s) => requiredLongList(s, 'ids'), `'ids': Failed to convert value of type 'java.lang.String[]' to required type 'java.util.List'; For input string: "xy"`],
    ['ids=1,2&ids=3', (s) => requiredLongList(s, 'ids'), `'ids': Failed to convert value of type 'java.lang.String[]' to required type 'java.util.List'; For input string: "1,2"`],
    ['flag=+Maybe+', (s) => optionalBool(s, 'flag'), `'flag': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Boolean'; Invalid boolean value [ Maybe ]`],
    ['flag=maybe&flag=true', (s) => optionalBool(s, 'flag'), `'flag': Failed to convert value of type 'java.lang.String[]' to required type 'java.lang.Boolean'; Invalid boolean value [maybe,true]`],
  ];
  it.each(cases)('%s', (query, call, want) => {
    expect(messageOf(() => call(source(query)))).toBe(prefix + want);
  });

  it('合法值：多个值取第一个、十六进制、空白为 null、缺参报错', () => {
    expect(requiredLong(source('id=1&id=x'), 'id')).toBe(1n);
    expect(requiredLong(source('id=0x1F'), 'id')).toBe(31n);
    expect(requiredLong(source('id=-%2310'), 'id')).toBe(-16n);
    expect(optionalLong(source('id=+'), 'id')).toBeNull();
    expect(optionalLong(source(''), 'id')).toBeNull();
    expect(messageOf(() => requiredLong(source('id='), 'id'))).toBe('400:请求参数缺失:id');
    expect(messageOf(() => requiredLong(source('id=9223372036854775808'), 'id'))).toContain('For input string: "9223372036854775808"');
    expect(optionalBool(source('flag=true&flag=maybe'), 'flag')).toBe(true);
    expect(optionalBool(source('flag=+'), 'flag')).toBeNull();
    expect(optionalBool(source('flag=OFF'), 'flag')).toBe(false);
  });

  it('List<Long>：单个空串为空集合，空段为 null 成员', () => {
    const lists: Array<[string, number, number, boolean]> = [
      ['ids=', 0, -1, true],
      ['ids=,', 0, 0, false],
      ['ids=+', 0, 0, false],
      ['ids=&ids=1', 1, 0, false],
      ['ids=1&ids=', 1, 1, false],
      ['ids[]=1&ids[]=2', 2, -1, false],
    ];
    for (const [query, values, nullAt, empty] of lists) {
      const ids = requiredLongList(source(query), 'ids');
      expect([ids.values.length, ids.nullAt, ids.empty], query).toEqual([values, nullAt, empty]);
    }
    const mixed = requiredLongList(source('ids=1,,2'), 'ids');
    expect(mixed.values).toEqual([1n, 2n]);
    expect(mixed.beforeNull).toEqual([1n]);
    expect(mixed.hasNull).toBe(true);
    expect(messageOf(() => requiredLongList(source(''), 'ids'))).toBe('400:请求参数缺失:ids');
  });

  it('List<String>：单个值拆分并 trim，多个值原样', () => {
    expect(requiredStringList(source('t='), 't')).toEqual([]);
    expect(requiredStringList(source('t=+a+,,b'), 't')).toEqual(['a', '', 'b']);
    expect(requiredStringList(source('t=%C2%A0a'), 't')).toEqual([' a']);
    expect(requiredStringList(source('t=+a&t=b,c'), 't')).toEqual([' a', 'b,c']);
  });
});

describe('查询对象绑定', () => {
  it('缺省分页 1/10，校验文案按 @Valid', () => {
    const binder = new QueryBinder(source(''));
    expect(binder.page(true)).toEqual({ pageNo: 1, pageSize: 10 });
    binder.done();
    const cases: Array<[string, string]> = [
      ['pageNo=', '400:请求参数不正确:页码不能为空'],
      ['pageNo=0', '400:请求参数不正确:页码最小值为 1'],
      ['pageSize=', '400:请求参数不正确:每页条数不能为空'],
      ['pageSize=0', '400:请求参数不正确:每页条数最小值为 1'],
      ['pageSize=201', '400:请求参数不正确:每页条数最大值为 200'],
    ];
    for (const [query, want] of cases) {
      const b = new QueryBinder(source(query));
      b.page(true);
      expect(messageOf(() => b.done()), query).toBe(want);
    }
  });

  it('不校验时显式空值保留为 null，-1 原样', () => {
    const b = new QueryBinder(source('pageNo=&pageSize=-1'));
    expect(b.page(false)).toEqual({ pageNo: null, pageSize: -1 });
    b.done();
  });

  it('类型错误先于校验，多个时按参数名排序取第一个', () => {
    const b = new QueryBinder(source('status=x&pageSize=0&name=a&createTime=bad'));
    b.page(true);
    b.string('name');
    b.int('status');
    b.timeRange('createTime');
    expect(messageOf(() => b.done())).toBe(
      "400:请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDateTime[]' for property 'createTime'; " +
        'Failed to convert from type [java.lang.String] to type [java.time.LocalDateTime] for value [bad]',
    );
    const c = new QueryBinder(source('status=x'));
    c.int('status');
    expect(messageOf(() => c.done())).toBe(
      `400:请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Integer' for property 'status'; For input string: "x"`,
    );
  });

  it('时间区间：qs 下标、重复参数、逗号分隔', () => {
    const indexed = new QueryBinder(source('createTime[0]=2024-01-01+00:00:00&createTime[1]=2024-12-31+23:59:59'));
    expect(indexed.timeRange('createTime')).toEqual(['2024-01-01 00:00:00', '2024-12-31 23:59:59']);
    const repeated = new QueryBinder(source('createTime=2024-01-01+00:00:00&createTime=2024-02-01+00:00:00'));
    expect(repeated.timeRange('createTime')).toEqual(['2024-01-01 00:00:00', '2024-02-01 00:00:00']);
    const comma = new QueryBinder(source('createTime=2024-01-01+00:00:00,'));
    expect(comma.timeRange('createTime')).toEqual(['2024-01-01 00:00:00', null]);
  });

  it('时间区间：第三项及以后同样要能转换（Spring 转换整个数组），只返回前两项', () => {
    // 回显：逗号写法为整个原值，重复参数为第一个值，下标写法为该项
    for (const [query, shown] of [
      ['createTime=2024-01-01+00:00:00,2024-12-31+23:59:59,bad', 'for value [2024-01-01 00:00:00,2024-12-31 23:59:59,bad]'],
      ['createTime=2024-01-01+00:00:00&createTime=2024-12-31+23:59:59&createTime=bad', 'for value [2024-01-01 00:00:00]'],
      ['createTime[0]=2024-01-01+00:00:00&createTime[1]=2024-12-31+23:59:59&createTime[2]=bad', "for property 'createTime[2]'"],
      ['createTime[0]=2024-01-01+00:00:00&createTime[5]=bad', 'for value [bad]'],
    ] as const) {
      const b = new QueryBinder(source(query));
      b.timeRange('createTime');
      expect(messageOf(() => b.done())).toContain(shown);
    }
    for (const query of [
      'createTime=2024-01-01+00:00:00,2024-12-31+23:59:59,2025-01-01+00:00:00',
      'createTime[0]=2024-01-01+00:00:00&createTime[1]=2024-12-31+23:59:59&createTime[2]=2025-01-01+00:00:00',
    ]) {
      const b = new QueryBinder(source(query));
      expect(b.timeRange('createTime')).toEqual(['2024-01-01 00:00:00', '2024-12-31 23:59:59']);
      b.done();
    }
    // 下标写法的空缺按 null
    const sparse = new QueryBinder(source('createTime[1]=2024-12-31+23:59:59'));
    expect(sparse.timeRange('createTime')).toEqual([null, '2024-12-31 23:59:59']);
  });

  it('时间区间：下标 ≥ 256 超出 Spring 自动扩容，合法值或空串按系统异常，不合法值仍是参数错误', () => {
    const last = new QueryBinder(source('createTime[255]=2024-01-01+00:00:00&createTime[0]=2024-01-01+00:00:00'));
    expect(last.timeRange('createTime')).toEqual(['2024-01-01 00:00:00', null]);
    last.done();
    for (const query of ['createTime[256]=2024-01-01+00:00:00', 'createTime[256]=', 'createTime[0]=bad&createTime[00300]=2024-01-01+00:00:00']) {
      const b = new QueryBinder(source(query));
      expect(() => b.timeRange('createTime'), query).toThrow(SystemError);
    }
    const bad = new QueryBinder(source('createTime[256]=bad'));
    expect(bad.timeRange('createTime')).toEqual([null, null]);
    expect(messageOf(() => bad.done())).toContain('for value [bad]');
    // 其他参数名不受影响
    const other = new QueryBinder(source('updateTime[300]=2024-01-01+00:00:00'));
    expect(other.timeRange('createTime')).toEqual([null, null]);
    other.done();
  });

  it('LocalDateTime 解析', () => {
    expect(parseLocalDateTime('2024-02-29 12:00:00')).toBe('2024-02-29 12:00:00');
    expect(parseLocalDateTime('2023-02-29 12:00:00')).toBeNull();
    expect(parseLocalDateTime('2024-01-01 12:00')).toBeNull();
    expect(parseLocalDateTime('2024-01-01T12:00')).toBe('2024-01-01 12:00:00');
    expect(parseLocalDateTime('2024-01-01T12:00:01.5')).toBe('2024-01-01 12:00:01.5');
  });
});
