import { describe, expect, it } from 'vitest';

import { evaluateKeyExpression } from './expression.js';

const variables = {
  id: 7n,
  reqVO: { mobile: '13800000000', nested: { code: 'A1' }, tags: ['x', 'y'], none: null },
  name: "it's",
};

describe('evaluateKeyExpression', () => {
  it('读取变量与属性', () => {
    expect(evaluateKeyExpression('#reqVO.mobile', variables)).toBe('13800000000');
    expect(evaluateKeyExpression('#reqVO.nested.code', variables)).toBe('A1');
    expect(evaluateKeyExpression('#id', variables)).toBe('7');
    expect(evaluateKeyExpression("#reqVO['mobile']", variables)).toBe('13800000000');
    expect(evaluateKeyExpression('#reqVO.tags[1]', variables)).toBe('y');
  });

  it('多项按字符串拼接，null 记为 null', () => {
    expect(evaluateKeyExpression("'sms:' + #reqVO.mobile + ':' + 3", variables)).toBe('sms:13800000000:3');
    expect(evaluateKeyExpression("'a' + #missing", variables)).toBe('anull');
  });

  it('字符串字面量里两个单引号表示一个', () => {
    expect(evaluateKeyExpression("'it''s'", variables)).toBe("it's");
    expect(evaluateKeyExpression("#name + '!'", variables)).toBe("it's!");
  });

  it('单项取到 null 返回 null，对 null 取属性抛错，?. 返回 null', () => {
    expect(evaluateKeyExpression('#missing', variables)).toBeNull();
    expect(evaluateKeyExpression('#reqVO.none', variables)).toBeNull();
    expect(() => evaluateKeyExpression('#reqVO.none.x', variables)).toThrow('null');
    expect(evaluateKeyExpression('#reqVO.none?.x', variables)).toBeNull();
  });

  it('不存在的属性与危险属性抛错', () => {
    expect(() => evaluateKeyExpression('#reqVO.unknown', variables)).toThrow('不存在');
    expect(() => evaluateKeyExpression('#reqVO.constructor', variables)).toThrow('不存在');
    expect(() => evaluateKeyExpression('#reqVO.__proto__', variables)).toThrow('不存在');
    expect(() => evaluateKeyExpression("#reqVO['constructor']", variables)).toThrow('不存在');
  });

  it('不支持方法调用、运算与其它语法', () => {
    expect(() => evaluateKeyExpression('#reqVO.mobile.toString()', variables)).toThrow();
    expect(() => evaluateKeyExpression('T(java.lang.Runtime).getRuntime()', variables)).toThrow();
    expect(() => evaluateKeyExpression('#a - #b', variables)).toThrow();
    expect(() => evaluateKeyExpression("'abc", variables)).toThrow('没有结束');
    expect(() => evaluateKeyExpression('', variables)).toThrow('语法');
    expect(() => evaluateKeyExpression('#a +', variables)).toThrow('语法');
  });
});
