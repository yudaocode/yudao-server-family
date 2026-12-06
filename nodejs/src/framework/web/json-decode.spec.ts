import { describe, expect, it } from 'vitest';

import { ServiceException, SystemError } from '../exception/service-exception.js';
import { coerceField, decodeJsonBytes, javaParseInteger, JsonNumber, requireObject } from './json-decode.js';

const decode = (text: string) => decodeJsonBytes(Buffer.from(text, 'utf8'));

function messageOf(action: () => unknown): string {
  try {
    action();
  } catch (error) {
    if (error instanceof ServiceException) {
      return `${error.code}:${error.message}`;
    }
    if (error instanceof SystemError) {
      return 'system';
    }
    throw error;
  }
  return 'ok';
}

describe('decodeJsonBytes', () => {
  it('保留数字原文，跳过 BOM，忽略根值之后的输入', () => {
    const value = requireObject(decode('\uFEFF{"id": 9007199254740993, "x": 1.50} trailing'));
    expect(value.id).toEqual(new JsonNumber('9007199254740993'));
    expect(value.x).toEqual(new JsonNumber('1.50'));
  });

  it('请求体缺失、只有空白、语法错误、根值不是对象', () => {
    expect(messageOf(() => decode(''))).toBe('400:请求参数类型错误: request body 缺失');
    expect(messageOf(() => decode('null'))).toBe('400:请求参数类型错误: request body 缺失');
    expect(messageOf(() => decode(' \n'))).toBe('400:请求参数类型错误');
    expect(messageOf(() => decode('{"a":'))).toBe('system');
    expect(messageOf(() => requireObject(decode('[1]')))).toBe('400:请求参数类型错误');
  });
});

describe('coerceField', () => {
  it('字符串字段接受数字与布尔的原文，拒绝对象', () => {
    expect(coerceField('string', new JsonNumber('1.0'), 'name')).toBe('1.0');
    expect(coerceField('string', true, 'name')).toBe('true');
    expect(messageOf(() => coerceField('string', { a: null }, 'name'))).toBe('400:请求参数类型错误:name');
  });

  it('整数字段按 Jackson：字符串去空白解析，小数截断，越界为系统异常', () => {
    expect(coerceField('integer', ' 12 ', 'n')).toBe(12);
    expect(coerceField('integer', '', 'n')).toBeNull();
    expect(coerceField('integer', new JsonNumber('3.9'), 'n')).toBe(3);
    expect(messageOf(() => coerceField('integer', 'abc', 'n'))).toBe('400:请求参数类型错误:abc');
    expect(messageOf(() => coerceField('integer', new JsonNumber('2147483648'), 'n'))).toBe('system');
    expect(messageOf(() => coerceField('integer', false, 'n'))).toBe('400:请求参数类型错误:n');
  });

  it('长整数字段保留 bigint 精度', () => {
    expect(coerceField('long', new JsonNumber('9223372036854775807'), 'id')).toBe(9223372036854775807n);
  });

  it('布尔字段', () => {
    expect(coerceField('boolean', 'TRUE', 'b')).toBe(true);
    expect(coerceField('boolean', new JsonNumber('0'), 'b')).toBe(false);
    expect(messageOf(() => coerceField('boolean', 'yes', 'b'))).toBe('400:请求参数类型错误:yes');
  });
});

describe('javaParseInteger', () => {
  it('接受 Unicode 十进制数字与符号', () => {
    expect(javaParseInteger('+١٢', -100n, 100n)).toBe(12n);
    expect(javaParseInteger('-', -100n, 100n)).toBeNull();
    expect(javaParseInteger('101', -100n, 100n)).toBeNull();
  });
});
