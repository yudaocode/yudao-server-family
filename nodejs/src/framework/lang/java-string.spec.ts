import { describe, expect, it } from 'vitest';

import { hutoolTrim, isBlank, isBlankChar, isTypeJson } from './java-string.js';

describe('Hutool 空白字符', () => {
  it('CharUtil#isBlankChar 5.8.48 的额外字符', () => {
    for (const codePoint of [0xfeff, 0x202a, 0x0000, 0x3164, 0x2800, 0x200c, 0x180e, 0x20, 0x3000, 0x00a0]) {
      expect(isBlankChar(codePoint), codePoint.toString(16)).toBe(true);
    }
    for (const codePoint of [0x200b, 0x200d, 0x61, 0x7b]) {
      expect(isBlankChar(codePoint), codePoint.toString(16)).toBe(false);
    }
    expect(isBlank('‌　 ')).toBe(true);
  });

  it('StrUtil#trim 去掉首尾空白字符', () => {
    expect(hutoolTrim('‌  a b 　﻿')).toBe('a b');
    expect(hutoolTrim('​ a')).toBe('​ a');
  });

  it('JSONUtil#isTypeJSON 只看首尾字符', () => {
    for (const value of ['{}', '[]', ' [x] ', '{not json}', '‌{"a":1}　']) {
      expect(isTypeJson(value), value).toBe(true);
    }
    for (const value of ['', ' ', '{', 'abc', ' {x ', '{]', '"{}"']) {
      expect(isTypeJson(value), value).toBe(false);
    }
  });
});
