import { describe, expect, it } from 'vitest';

import { parseJavaJson } from '../common/util/json/json-value.js';
import { toJacksonJson } from './java-json-response.js';
import { toWire } from './wire.js';

describe('toJacksonJson', () => {
  it('与 toWire + JSON.stringify 在普通值上一致', () => {
    const value = {
      id: 1024n,
      big: 9007199254740991n,
      small: -9007199254740990n,
      name: '张三',
      list: [1, 2, null, undefined],
      flag: false,
      time: new Date(1_700_000_000_123),
      nested: { a: [], b: {} },
      missing: undefined,
    };
    expect(toJacksonJson(value)).toBe(JSON.stringify(toWire(value)));
  });

  it('字符串按 Jackson 转义：控制字符的十六进制大写，其余字符原样', () => {
    expect(toJacksonJson('\u0000\u001f\u007f"\\/ \n')).toBe('"\\u0000\\u001F\u007f\\"\\\\/ \\n"');
    expect(JSON.stringify('\u001f')).toBe('"\\u001f"');
  });

  it('JavaValue 原样按 Java 的文本写出：键顺序、数字原文、Long 的字符串边界', () => {
    const params = parseJavaJson('{"b":1.0,"2":9007199254740991,"a":1E5,"1":[0.0001,-0]}');
    expect(toJacksonJson({ templateParams: params, id: 1n })).toBe(
      '{"templateParams":{"b":1.0,"2":"9007199254740991","a":100000.0,"1":[1.0E-4,0]},"id":1}',
    );
    // JSON.stringify 无法做到这些
    expect(JSON.stringify(toWire({ b: 1.0, 2: 1 }))).toBe('{"2":1,"b":1}');
  });

  it('不支持的值抛错', () => {
    expect(() => toJacksonJson(Number.NaN)).toThrow(TypeError);
    expect(() => toJacksonJson(() => 1)).toThrow(TypeError);
  });
});
