import { describe, expect, it } from 'vitest';

import { mobile, url } from '../../../web/binding/dto.js';
import { isParsableUrl, parseJavaInteger } from './url-spec.js';

describe('isParsableUrl', () => {
  // 期望来自 JDK `new java.net.URL(spec)` 实跑（与 Go javaurl_test.go 相同的样例）
  const cases: Array<[string, boolean]> = [
    ['http://a.com', true],
    ['http://a.com:80/x', true],
    ['http://a.com:x/x', false],
    ['http://a.com:/x', true],
    ['http://a.com:-1/', true],
    ['http://a.com:-2/', false],
    ['http://a.com:+80/', true],
    ['http://a.com:99999999999/', false],
    ['http://a.com:65536/', true],
    ['http://u@a.com:8x/', false],
    ['http://u@v@a.com:8x/', true],
    ['http://[::1]:80/', true],
    ['http://[::1/', false],
    ['http://[::1]x/]\tMalformedURLException: Invalid authority field: [::1', false],
    ['http://[::1]:y/', false],
    ['http://a.com:8x?q', false],
    ['http://a.com?x:y', true],
    ['http://a.com/p:8x', true],
    ['http://a.com#:8x', true],
    ['http://a.com:8x#f', false],
    ['  http://a.com:8x ', false],
    ['url:http://a.com', true],
    ['URL:http://a.com:8x', false],
    ['HTTP://a.com', true],
    ['https://a.com:443', true],
    ['ftp://a.com:2x', false],
    ['file:///tmp/a', true],
    ['file://h:9x/a', false],
    ['jar:http://a.com!/x', true],
    ['jar:http://a.com/x', false],
    ['mailto:a@b.com', true],
    ['jrt:/java.base', true],
    ['http:', true],
    ['http:a.com:8x', true],
    ['http:/a.com:8x', true],
    ['http://', true],
    ['http://:80', true],
    ['http://a.com:8 0/', false],
    ['1http://a.com', false],
    ['ht tp://a.com', false],
    ['x-y://a', false],
    ['data:text/plain,1', false],
    ['http://a.com:٨٠/', true],
    ['http://a.com:0x50/', false],
    ['http:\\\\a.com:8x', true],
  ];

  it.each(cases)('%j → %s', (spec, ok) => {
    expect(isParsableUrl(spec)).toBe(ok);
  });

  it('Integer.parseInt 的符号、Unicode 数字与溢出', () => {
    expect(parseJavaInteger('-1')).toBe(-1);
    expect(parseJavaInteger('+80')).toBe(80);
    expect(parseJavaInteger('٨٠')).toBe(80);
    expect(parseJavaInteger('2147483647')).toBe(2147483647);
    expect(parseJavaInteger('2147483648')).toBeNull();
    expect(parseJavaInteger('-2147483648')).toBe(-2147483648);
    expect(parseJavaInteger('-')).toBeNull();
    expect(parseJavaInteger('8x')).toBeNull();
  });
});

describe('@Mobile 与 @URL 规则', () => {
  it('空值通过，其余按正则或 java.net.URL', () => {
    const rule = mobile('手机号格式不正确');
    expect([null, '', '13800138000', '+8613800138000'].map((value) => rule.test(value))).toEqual([true, true, true, true]);
    expect([' ', '12345', '12800138000'].map((value) => rule.test(value))).toEqual([false, false, false]);
    const avatar = url('头像地址格式不正确');
    expect([null, '', 'http://a.com:8080/a.png'].map((value) => avatar.test(value))).toEqual([true, true, true]);
    expect(['http://a.com:8x/a.png', 'a.png'].map((value) => avatar.test(value))).toEqual([false, false]);
  });
});
