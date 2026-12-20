import { describe, expect, it } from 'vitest';

import type { ServiceException } from '../../common/exception/service-exception.js';
import { defaultInt } from './default-param.js';
import type { ParamSource } from './request-params.js';

function source(values: string[]): ParamSource {
  return { raw: () => values, all: () => values, names: () => [] };
}

function run(values: string[]): string {
  try {
    return String(defaultInt(source(values), 'size', 10));
  } catch (error) {
    return `${(error as ServiceException).code}:${(error as ServiceException).message}`;
  }
}

const mismatch = (type: string, value: string): string =>
  `400:请求参数类型错误:Method parameter 'size': Failed to convert value of type '${type}' to required type 'java.lang.Integer'; For input string: "${value}"`;

/** 期望值同 e2e 的 MyNotifyMessageTest（Go 侧 Spring 6.2.19 实跑）。 */
describe('@RequestParam(defaultValue) Integer', () => {
  it('缺参、空串、只有空白、重复参数的首项是字面空串：默认值', () => {
    expect(run([])).toBe('10');
    expect(run([''])).toBe('10');
    expect(run([' '])).toBe('10');
    expect(run(['\t'])).toBe('10');
    expect(run(['', 'abc'])).toBe('10');
  });

  it('首项能转换时取它，忽略其余', () => {
    expect(run(['2', 'abc'])).toBe('2');
    expect(run(['0'])).toBe('0');
    expect(run(['-1'])).toBe('-1');
    expect(run([' 7 '])).toBe('7');
  });

  it('转换失败', () => {
    expect(run(['abc'])).toBe(mismatch('java.lang.String', 'abc'));
    // 重复参数首项只有空白：回退到逗号拼接后的整串转换
    expect(run([' ', '5'])).toBe(mismatch('java.lang.String[]', ',5'));
    expect(run(['\t', ' '])).toBe(mismatch('java.lang.String[]', ','));
    expect(run(['x', '5'])).toBe(mismatch('java.lang.String[]', 'x,5'));
  });
});
