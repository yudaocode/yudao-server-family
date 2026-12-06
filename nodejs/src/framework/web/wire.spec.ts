import { describe, expect, it } from 'vitest';

import { longToWire, toWire } from './wire.js';

describe('longToWire', () => {
  it('安全整数开区间内输出数字，边界与以外输出字符串', () => {
    expect(longToWire(9007199254740990n)).toBe(9007199254740990);
    expect(longToWire(-9007199254740990n)).toBe(-9007199254740990);
    expect(longToWire(9007199254740991n)).toBe('9007199254740991');
    expect(longToWire(-9007199254740991n)).toBe('-9007199254740991');
    expect(longToWire(9223372036854775807n)).toBe('9223372036854775807');
    expect(longToWire(0n)).toBe(0);
  });
});

describe('toWire', () => {
  it('Date 输出毫秒时间戳，undefined 输出 null，保留字段顺序与空数组', () => {
    const wire = toWire({ b: 1n, a: new Date(1700000000123), c: undefined, d: [], e: null });
    expect(JSON.stringify(wire)).toBe('{"b":1,"a":1700000000123,"c":null,"d":[],"e":null}');
  });

  it('嵌套数组与对象里的 bigint 同样转换', () => {
    expect(toWire([{ id: 9007199254740991n }, 2n])).toEqual([{ id: '9007199254740991' }, 2]);
  });
});
