import { describe, expect, it } from 'vitest';

import { email, isEmail, notBlank } from './dto.js';

describe('Bean Validation 规则', () => {
  it('@NotBlank 按 String#trim（不大于 U+0020 的字符）', () => {
    const rule = notBlank('x');
    expect(rule.test(null)).toBe(false);
    expect(rule.test('')).toBe(false);
    expect(rule.test(' \t\n')).toBe(false);
    expect(rule.test('\u0001')).toBe(false);
    expect(rule.test(' ')).toBe(true);
    expect(rule.test(' a ')).toBe(true);
  });

  it('@Email 同 Hibernate Validator 8', () => {
    const valid = ['a@b', 'a.b@c.d', 'user+tag@example.com', '"a b"@c', '中文@例子.中国', 'a@[127.0.0.1]', ''];
    const invalid = ['a', '@b', 'a@', 'a@b.', '.a@b', 'a..b@c', 'a@-b.c', 'a b@c', `${'a'.repeat(65)}@b`, `a@${'b'.repeat(64)}.c`];
    for (const value of valid) {
      expect(isEmail(value), value).toBe(true);
    }
    for (const value of invalid) {
      expect(isEmail(value), value).toBe(false);
    }
    expect(email('x').test(null)).toBe(true);
  });

  it('@Email 的 IP 域名与引号写法同 Hibernate Validator 8.0.3 实跑结果', () => {
    const valid = [
      ...['[1.2.3.4]', '[999.1.1.1]', '[IPv6:::1]', '[ipv6:2001:DB8::1]', '[IPv6:1:2:3:4:5:6:7:8]', '[IPv6:::]', '[IPv6:1:2:3::5:6:7:8]'],
      ...['[IPv6:::ffff:1.2.3.4]', '[IPv6:64:ff9b::1.2.3.4]', '[IPv6:fe80::1%eth0]'],
    ].map((domain) => `a@${domain}`);
    const invalid = [
      ...['[1234.1.1.1]', '[1.2.3]', '[1.2.3.4.5]', '[::1]', '[2001:db8::1]', '[1]', '[a]', '[]', '[IPv6:]', '[IPv6::1]'],
      ...['[IPv6:1:2:3:4:5:6:7]', '[IPv6:1::2::3]', '[IPv6:12345::1]', '[IPv6:::ffff:999.2.3.4]'],
    ].map((domain) => `a@${domain}`);
    valid.push(String.raw`"a\\b"@c`, String.raw`"a\"b"@c`);
    invalid.push('"a"b"@c', String.raw`"a\b"@c`, '""@c');
    for (const value of valid) {
      expect(isEmail(value), value).toBe(true);
    }
    for (const value of invalid) {
      expect(isEmail(value), value).toBe(false);
    }
  });
});
