import { describe, expect, it } from 'vitest';

import { jacksonBlank, JavaJsonLimitError, JavaJsonSyntaxError, JavaValue, parseJavaJson } from './java-value.js';

/**
 * 与 Go framework/javajson 的用例相同；期望值来自 NotifyProbe（Jackson 2.21.4、hutool 5.8.48、JDK 17）实跑
 * （Go 的 output/go/notify-probe）。
 */
describe('JavaValue 读取', () => {
  it('数字按 Jackson 的 getNumberType 分成 Integer、Long、BigInteger、Double', () => {
    const value = parseJavaJson(
      '{"i":2147483647,"l":2147483648,"n":-2147483649,"b":9223372036854775808,"z":-0,"d":1.0,"e":1e2,"s":"x","t":true,"o":{},"a":[],"x":null}',
    );
    const kinds = Object.fromEntries(value.keys().map((key) => [key, value.get(key).kind]));
    expect(kinds).toEqual({
      i: 'int',
      l: 'long',
      n: 'long',
      b: 'bigint',
      z: 'int',
      d: 'double',
      e: 'double',
      s: 'string',
      t: 'bool',
      o: 'object',
      a: 'array',
      x: 'null',
    });
    expect(value.keys().join(',')).toBe('i,l,n,b,z,d,e,s,t,o,a,x');
    expect(value.get('missing').kind).toBe('null');
    expect(value.get('z').numberSource).toBe('-0');
  });

  it('JSON 与 Object#toString', () => {
    const cases: Array<[string, string, string]> = [
      ['9007199254740991', '"9007199254740991"', '9007199254740991'],
      ['-9007199254740991', '"-9007199254740991"', '-9007199254740991'],
      ['9007199254740990', '9007199254740990', '9007199254740990'],
      ['9223372036854775807', '"9223372036854775807"', '9223372036854775807'],
      ['9223372036854775808', '9223372036854775808', '9223372036854775808'],
      ['-0', '0', '0'],
      ['-0.0', '-0.0', '-0.0'],
      ['1E400', '"Infinity"', 'Infinity'],
      ['-1e400', '"-Infinity"', '-Infinity'],
      ['0.0001', '1.0E-4', '1.0E-4'],
      ['10000000.0', '1.0E7', '1.0E7'],
      ['12345678.9', '1.23456789E7', '1.23456789E7'],
      ['4.9e-324', '4.9E-324', '4.9E-324'],
      ['123456789012345678901234567890.5', '1.2345678901234568E29', '1.2345678901234568E29'],
      ['{"a":1,"b":[1,"x",null,{"c":2.5}]}', '{"a":1,"b":[1,"x",null,{"c":2.5}]}', '{a=1, b=[1, x, null, {c=2.5}]}'],
      ['[[1,2],{"k":null}]', '[[1,2],{"k":null}]', '[[1, 2], {k=null}]'],
      ['{}', '{}', '{}'],
      ['[]', '[]', '[]'],
      ['"\\u0000\\u001f\\"\\\\\\/\\n😀\\u007f"', '"\\u0000\\u001F\\"\\\\/\\n😀\u007f"', '\u0000\u001f"\\/\n😀\u007f'],
      ['null', 'null', 'null'],
    ];
    for (const [raw, json, java] of cases) {
      const value = parseJavaJson(raw);
      expect(value.toJson(), raw).toBe(json);
      expect(value.toJavaString(), raw).toBe(java);
    }
  });

  it('JDK 17 Double#toString 不是最短的值与实现不同（1e23，Go 同样）', () => {
    // JDK 17 输出 9.999999999999999E22；这里是能还原该 double 的最短十进制
    expect(parseJavaJson('1e23').toJson()).toBe('1.0E23');
  });

  it('对象的键顺序：重复的键位置不变取最后的值，数组下标形式的键不重排', () => {
    expect(parseJavaJson('{"name":"a","id":1,"name":"b"}').toJson()).toBe('{"name":"b","id":1}');
    expect(parseJavaJson('{"b":1,"2":2,"a":3,"1":4}').toJson()).toBe('{"b":1,"2":2,"a":3,"1":4}');
    expect(parseJavaJson('{"b":1,"2":2,"1":4}').keys()).toEqual(['b', '2', '1']);
  });

  it('只读第一个根值，其后的文本忽略；根标量后必须是空白', () => {
    expect(parseJavaJson('{"a":1} trailing').toJson()).toBe('{"a":1}');
    expect(parseJavaJson('[1] [2]').toJson()).toBe('[1]');
    expect(parseJavaJson('null x').isNull).toBe(true);
    expect(() => parseJavaJson('1x')).toThrow(JavaJsonSyntaxError);
    expect(() => parseJavaJson('nullx')).toThrow(JavaJsonSyntaxError);
  });

  it('语法错误', () => {
    for (const raw of ['', '   ', '{', '{"a"}', '{"a":}', '[1,]', '{"a":1,}', '01', '1.', '-', '+1', '.5', "{'a':1}", '"a\nb"', '"\\x"', '"\\u12"', '\u00a0']) {
      expect(() => parseJavaJson(raw), JSON.stringify(raw)).toThrow(JavaJsonSyntaxError);
    }
  });

  it('Jackson 的读取上限：嵌套深度、数字长度、名称与字符串长度', () => {
    const limits = [
      '['.repeat(1001) + ']'.repeat(1001),
      '1'.repeat(1001),
      `0.${'1'.repeat(1000)}`,
      `{"${'k'.repeat(50_001)}":1}`,
    ];
    for (const raw of limits) {
      expect(() => parseJavaJson(raw), raw.slice(0, 20)).toThrow(JavaJsonLimitError);
    }
    for (const raw of ['['.repeat(1000) + ']'.repeat(1000), '1'.repeat(1000), `{"${'k'.repeat(50_000)}":1}`]) {
      expect(() => parseJavaJson(raw), raw.slice(0, 20)).not.toThrow();
    }
    // 属性名按 UTF-8 字节计（Jackson 2.21.4 字节输入实跑）
    const names: Array<[string, boolean]> = [
      ['k'.repeat(50_000), false],
      ['k'.repeat(50_001), true],
      ['中'.repeat(16_666), false],
      ['中'.repeat(16_667), true],
      ['😀'.repeat(12_500), false],
      ['😀'.repeat(12_501), true],
    ];
    for (const [name, limited] of names) {
      const parse = (): JavaValue => parseJavaJson(`{"${name}":1}`);
      if (limited) {
        expect(parse).toThrow(JavaJsonLimitError);
      } else {
        expect(parse).not.toThrow();
      }
    }
    // 字符串值按 UTF-16 码元计，名称的字节上限不作用于值
    expect(() => parseJavaJson(`{"k":"${'中'.repeat(16_667)}"}`)).not.toThrow();
  });

  it('with 替换已有键的值，位置不变，原值不变', () => {
    const value = parseJavaJson('{"a":1,"code":"x","b":[1]}');
    const masked = value.with('code', JavaValue.string('**'));
    expect(masked.toJson()).toBe('{"a":1,"code":"**","b":[1]}');
    expect(value.toJson()).toBe('{"a":1,"code":"x","b":[1]}');
    expect(value.with('none', JavaValue.string('y')).toJson()).toBe(value.toJson());
    expect(JavaValue.string('y').with('a', JavaValue.NULL).toJson()).toBe('"y"');
    expect(masked.get('code').text).toBe('**');
    expect(masked.get('a').text).toBeNull();
  });

  it('jacksonBlank：每个字符都不大于 U+0020', () => {
    expect(jacksonBlank('')).toBe(true);
    expect(jacksonBlank(' \t\n\u0001')).toBe(true);
    expect(jacksonBlank('\u00a0')).toBe(false);
    expect(jacksonBlank(' x ')).toBe(false);
  });
});
