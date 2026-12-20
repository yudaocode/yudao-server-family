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
});
